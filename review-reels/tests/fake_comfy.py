"""ComfyUI 흉내: 진짜와 같은 주소로 답하고, 받은 사진으로 '카메라가 다가가는' 영상을 만들어 준다 (그래픽카드·모델 없이).

진짜 모델이 하는 나쁜 버릇도 흉내 낸다: 색이 짙어지고, 상품 옆에 없던 글자가 생긴다.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

NEAR = 0.09                                               # 가장 가까운 곳(아래쪽)이 끝에서 커지는 정도
FAR = 0.04


def went(p: np.ndarray, u: float) -> np.ndarray:
    """사진의 점 p(0~1)가 진행도 u 에서 있는 곳. 아래쪽(가까운 곳)일수록 많이 움직인다."""
    k = FAR + (NEAR - FAR) * p[..., 1:2]
    return p + (p - np.float32([0.5, 0.4])) * k * u


def imagine(photo: np.ndarray, n: int, still: bool = False) -> list[np.ndarray]:
    h, w = photo.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    g = np.stack([xx / (w - 1), yy / (h - 1)], axis=2)
    out = []
    for i in range(n):
        u = 0.0 if still else i / (n - 1)
        s = g.copy()
        for _ in range(6):                                 # 거꾸로 풀기: 화면의 점 g 에 원본의 어느 점이 오나
            s = g - (went(s, u) - s)
        f = cv2.remap(photo, s[..., 0] * (w - 1), s[..., 1] * (h - 1), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        if i > 2:                                          # AI 의 버릇: 색이 짙어지고 없던 글자가 생긴다
            f = np.clip((f.astype(np.float32) - 128) * 1.25 + np.float32([96, 122, 138]), 0, 255).astype(np.uint8)
            cv2.putText(f, "XQ", (int(w * 0.62), int(h * 0.5)), cv2.FONT_HERSHEY_DUPLEX, w / 500, (250, 250, 250), 1, cv2.LINE_AA)
        out.append(f)
    return out


def mp4(frames: list[np.ndarray], fps: float) -> bytes:
    h, w = frames[0].shape[:2]
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", "-pix_fmt", "yuv420p", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "-"],
                       input=np.stack(frames).tobytes(), capture_output=True, check=True)
    return r.stdout


class Comfy(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int = 0, models: tuple[str, ...] = (), argv: list[str] | None = None):
        super().__init__(("127.0.0.1", port), Handler)
        self.models, self.argv = models, argv or []
        self.photos: dict[str, bytes] = {}
        self.graphs: list[dict] = []
        self.jobs: dict[str, dict] = {}
        self.clips: dict[str, bytes] = {}
        self.canceled: list[str] = []
        self.how = "ok"                                   # ok | still(안 움직임) | memory(실패) | hang(안 끝남)

    def background(self) -> "Comfy":
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def say(self, body, status: int = 200, kind: str = "application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s: Comfy = self.server
        if self.path == "/api/system_stats":
            return self.say({"system": {"comfyui_version": "0.50.0", "argv": s.argv}, "devices": [{"name": "fake", "type": "cuda"}]})
        if self.path.startswith("/api/models/"):
            return self.say(list(s.models))
        if m := re.fullmatch(r"/api/history/([\w-]+)", self.path):
            return self.say({m[1]: s.jobs[m[1]]} if s.how != "hang" and m[1] in s.jobs else {})
        if m := re.search(r"/api/view\?filename=([\w-]+)\.mp4&subfolder=review-reels&type=output", self.path):
            return self.say(s.clips[m[1]], kind="video/mp4")
        self.say({"error": "not found"}, 404)

    def do_POST(self):
        s: Comfy = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/upload/image":
            name = re.search(rb'filename="([^"]+)"', raw)[1].decode()
            s.photos[name] = raw[raw.index(b"\r\n\r\n") + 4: raw.rindex(b"\r\n--")]
            return self.say({"name": name, "subfolder": "", "type": "input"})
        if m := re.fullmatch(r"/api/jobs/([\w-]+)/cancel", self.path):
            s.canceled.append(m[1])
            return self.say({"cancelled": True})
        if self.path != "/api/prompt":
            return self.say({"error": "not found"}, 404)
        g = json.loads(raw)["prompt"]
        for name, n in g.items():                          # 없는 칸을 가리키면 진짜처럼 거절한다
            for k, v in n["inputs"].items():
                if isinstance(v, list) and v[0] not in g:
                    return self.say({"error": {"message": "bad link"}, "node_errors": {name: {"class_type": n["class_type"], "errors": [
                        {"message": "bad link", "details": f"{k} → {v[0]}"}]}}}, 400)
        s.graphs.append(g)
        job = str(uuid.uuid4())
        if s.how == "memory":
            s.jobs[job] = {"status": {"status_str": "error", "messages": [["execution_error", {"exception_message": "Allocation on device: out of memory"}]]}, "outputs": {}}
            return self.say({"prompt_id": job})
        size = next(n["inputs"] for n in g.values() if "length" in n["inputs"])
        shot = next((n["inputs"]["image"] for n in g.values() if n["class_type"] == "LoadImage"), None)
        road = next((n["inputs"]["file"] for n in g.values() if n["class_type"] == "LoadVideo"), None)
        if road is not None and (road not in s.photos or not road.endswith(".mp4") or b"ftyp" not in s.photos[road][:16]):
            return self.say({"error": {"message": "no road"}, "node_errors": {}}, 400)
        im = cv2.imdecode(np.frombuffer(s.photos[shot], np.uint8), 1) if shot else np.full((size["height"], size["width"], 3), 90, np.uint8)
        fps = next(n["inputs"]["fps"] for n in g.values() if n["class_type"] == "CreateVideo")
        s.clips[job] = mp4(imagine(im, size["length"], s.how == "still"), fps)
        s.jobs[job] = {"status": {"status_str": "success", "messages": []},
                       "outputs": {"save": {"images": [{"filename": f"{job}.mp4", "subfolder": "review-reels", "type": "output"}], "animated": [True]}}}
        self.say({"prompt_id": job})


if __name__ == "__main__":                                # 설치된 ComfyUI 인 척: python main.py --base-directory … --port N
    Comfy(int(sys.argv[sys.argv.index("--port") + 1]), argv=sys.argv).serve_forever()
