"""Wan 2.2 — 메인 AI 영상 도구: 멈춘 사진을 움직이는 영상으로, 글을 분위기 영상으로.

Wan 2.2(https://github.com/Wan-Video/Wan2.2, Apache-2.0)를 내 그래픽카드로 돌린다. 공식 실행 코드는 그래픽 메모리가 24~80GB 필요해서,
Wan 팀이 안내하는 ComfyUI 연동으로 8GB 카드부터 되게 했다. 사진과 결과물은 이 PC 밖으로 나가지 않는다.

  python -m reels.wan status                                        설치됐는지, 무엇을 쓸 수 있는지
  python -m reels.wan move 사진.jpg --camera in -o 움직임.mp4          멈춘 사진에 카메라 움직임
  python -m reels.wan scene "steam rising from a mug" -o 분위기.mp4     글로 분위기 컷 (제품이 나오지 않는 화면만)
  python -m reels.wan start · stop                                  여러 번 쓸 때 켜 두기 · 끄기

릴스를 만들 때는 따로 부르지 않아도 된다. 설치돼 있으면 사진 컷에 알아서 카메라 움직임을 붙인다 (animate.py).
"""

from __future__ import annotations

import argparse
import atexit
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PORT = 8288                            # ComfyUI 기본(8188)과 겹치지 않게 따로 쓴다
LOCAL = {"127.0.0.1", "localhost", "::1"}
COMFY_COMMIT = "908b255d84823bcd8449ce149bdd1ef3706a6490"      # ComfyUI v0.50.0


class WanError(RuntimeError):
    """사용자에게 그대로 보여 줄 수 있는 문제."""


# ---------------------------------------------------------------- 모델 파일

@dataclass(frozen=True)
class File:
    folder: str
    name: str
    url: str
    size: int
    sha256: str


_WAN = "https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/5df3a4a3ed0628002308022198249dbbbd045d09/split_files/"
FILES = {
    "text": File("text_encoders", "umt5_xxl_int8_convrot.safetensors", _WAN + "text_encoders/umt5_xxl_int8_convrot.safetensors", 5690749617,
                 "79e9ab4946df522669350682a59efd9d9cf4f5db84b2e6f7e4e56d3647247c57"),
    # 5B: 사진→영상과 글→영상을 모두 하는 작은 모델 (24fps, 704×1280)
    "5b": File("diffusion_models", "wan2.2_ti2v_5B_fp16.safetensors", _WAN + "diffusion_models/wan2.2_ti2v_5B_fp16.safetensors", 9999658848,
               "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e"),
    "5b_vae": File("vae", "wan2.2_vae.safetensors", _WAN + "vae/wan2.2_vae.safetensors", 1409400960,
                   "e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156"),
    # 14B: 사진→영상 전용 큰 모델 (16fps, 앞 단계와 뒤 단계 모델이 따로)
    "14b_high": File("diffusion_models", "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
                     _WAN + "diffusion_models/wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", 14294742832,
                     "6122e79d55e0f235698d11d657f3b196c5273c830da00b2b013c5a048d5e6a42"),
    "14b_low": File("diffusion_models", "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
                    _WAN + "diffusion_models/wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", 14294742832,
                    "5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e"),
    "14b_fast_high": File("loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors",
                          _WAN + "loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", 1226977424,
                          "d176c808d6fc461999b68e321efcb7501b20b8c3797523ed0df14f7d1deff11e"),
    "14b_fast_low": File("loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors",
                         _WAN + "loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", 1226977424,
                         "024f21de095bc8fad9809ded3e9e49a2e170dcf27075da8145ba7d60d8aab7f9"),
    "14b_vae": File("vae", "wan_2.1_vae.safetensors", _WAN + "vae/wan_2.1_vae.safetensors", 253815318,
                    "2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b"),
}
MODELS = {"5b": ("text", "5b", "5b_vae"),
          "14b": ("text", "14b_high", "14b_low", "14b_fast_high", "14b_fast_low", "14b_vae")}


# ---------------------------------------------------------------- 어디에 설치했나

POINTER = Path.home() / ".review-reels-wan"      # 설치 프로그램이 설치 위치를 적어 두는 파일


def home() -> Path:
    """설치 폴더. 윈도우는 C:\\review-reels-wan (한글 이름이 섞인 사용자 폴더와 너무 긴 경로를 피한다). 다른 곳이면 설치할 때 --dir."""
    if os.environ.get("WAN_HOME"):
        return Path(os.environ["WAN_HOME"])
    if POINTER.is_file():
        return Path(POINTER.read_text(encoding="utf-8").strip())
    return Path(os.environ.get("SystemDrive", "C:") + "\\review-reels-wan") if os.name == "nt" else Path.home() / ".local/share/review-reels/wan"


def config() -> dict | None:
    """설치가 끝났으면 그 정보, 아니면 None."""
    f = home() / "wan.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if Path(d.get("python", "")).exists() else None


def available() -> bool:
    """이 PC 에서 Wan 2.2 를 쓸 수 있는지 (켜 보지는 않는다). 설치 끝의 시험 영상까지 성공한 것만."""
    return bool(os.environ.get("WAN_URL")) or bool((config() or {}).get("tested"))


# ---------------------------------------------------------------- 서버 (ComfyUI)

class Server:
    def __init__(self, url: str):
        u = urllib.parse.urlsplit(url if "://" in url else f"http://{url}")
        if u.scheme not in ("http", "https") or not u.hostname:
            raise WanError(f"WAN_URL 주소가 올바르지 않습니다: {url}")
        self.local = u.hostname in LOCAL
        if u.scheme == "http" and not self.local:
            raise WanError("다른 컴퓨터의 Wan 2.2 는 https 로 시작하는 주소만 씁니다 (http 는 사진이 그대로 보입니다).")
        self.base = f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}"
        self.data: Path | None = None                      # 우리가 설치한 서버면 그 자료 폴더
        self.logfile: Path | None = None
        self._http = urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if self.local else []))

    def call(self, path: str, body: bytes | dict | None = None, kind: str = "application/json", timeout: float = 30.0) -> bytes:
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        req = urllib.request.Request(self.base + path, data=data, headers={"User-Agent": "review-reels", **({"Content-Type": kind} if data is not None else {})})
        try:
            with self._http.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            raise WanError(f"Wan 2.2 가 요청을 받지 않았습니다 ({e.code}): {_why(text)}") from e
        except (urllib.error.URLError, OSError) as e:
            raise WanError(f"Wan 2.2 에 연결하지 못했습니다 ({self.base}): {getattr(e, 'reason', e)}") from e

    def json(self, path: str, body: dict | None = None, timeout: float = 30.0) -> dict:
        return json.loads(self.call(path, body, timeout=timeout) or b"{}")

    def stats(self) -> dict | None:
        try:
            d = self.json("/api/system_stats", timeout=5)
            return d if "devices" in d and "comfyui_version" in d.get("system", {}) else None
        except (WanError, ValueError):
            return None

    def models(self) -> list[str]:
        """받아 둔 모델: ["5b"] · ["5b", "14b"]"""
        have = {n for folder in ("diffusion_models", "vae", "loras", "text_encoders") for n in json.loads(self.call(f"/api/models/{folder}"))}
        return [m for m, files in MODELS.items() if all(FILES[f].name in have for f in files)]

    def upload(self, data: bytes, kind: str = "image/png") -> str:
        mark, name = uuid.uuid4().hex, f"{uuid.uuid4().hex}.{kind.split('/')[1]}"     # 원래 파일 이름은 보내지 않는다
        body = (f'--{mark}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: {kind}\r\n\r\n').encode() + data \
            + f"\r\n--{mark}--\r\n".encode()
        d = json.loads(self.call("/api/upload/image", body, f"multipart/form-data; boundary={mark}", 120))
        return d["name"]

    def _steps(self, since: int) -> tuple[int, int] | None:
        """우리가 켠 서버면 기록에서 몇 단계째인지 읽는다."""
        try:
            with open(self.logfile, "rb") as f:
                f.seek(since)
                found = re.findall(rb"(\d+)/(\d+) \[", f.read()[-4000:])
            return (int(found[-1][0]), int(found[-1][1])) if found else None
        except (OSError, TypeError):
            return None

    def run(self, graph: dict, log=print, timeout: float = 5400.0) -> bytes:
        """작업 하나를 돌려 완성된 영상(mp4)을 받는다."""
        out: dict = {}
        try:
            return self._run(graph, out, log, timeout)
        finally:
            self._tidy(graph, out)

    def _run(self, graph: dict, out: dict, log, timeout: float) -> bytes:
        since = self.logfile.stat().st_size if self.logfile and self.logfile.exists() else 0
        job = self.json("/api/prompt", {"prompt": graph}, timeout=60)["prompt_id"]
        t0, said = time.time(), None
        try:
            while True:
                time.sleep(1.0)
                try:
                    d = self.json(f"/api/history/{job}", timeout=60).get(job)
                except WanError as e:
                    if self.logfile is None or self.stats() is not None:
                        raise
                    raise WanError("Wan 2.2 가 도중에 꺼졌습니다. 메모리(RAM)가 모자라면 이렇게 됩니다. 다른 프로그램을 닫고 다시 해 보세요.") from e
                if d:
                    break
                step = self._steps(since)
                if step and step != said:
                    said = step
                    log(f"    {step[0]}/{step[1]}단계 ({time.time() - t0:.0f}초)")
                if time.time() - t0 > timeout:
                    raise WanError(f"{timeout / 60:.0f}분이 지나도 끝나지 않아 멈췄습니다.")
        except BaseException:                              # 시간 초과나 Ctrl+C 면 그래픽카드도 멈추게
            try:
                self.json(f"/api/jobs/{job}/cancel", {})
            except (WanError, ValueError):
                pass
            raise
        if d["status"]["status_str"] != "success":
            why = next((m[1] for m in d["status"].get("messages", []) if m[0] == "execution_error"), {})
            text = str(why.get("exception_message") or "이유를 알 수 없음")
            if "memory" in text.lower():
                raise WanError("그래픽 메모리가 모자랍니다. 다른 프로그램(게임·브라우저)을 닫고 다시 하거나 --small 로 작게 만들어 보세요.")
            raise WanError(f"만들지 못했습니다: {text.strip().splitlines()[0][:200]}")
        out.update(d["outputs"]["save"]["images"][0])
        return self.call("/api/view?" + urllib.parse.urlencode({k: out[k] for k in ("filename", "subfolder", "type")}), timeout=300)

    def _tidy(self, graph: dict, out: dict) -> None:
        """서버에 남은 사진과 영상을 지운다 (우리가 설치한 서버일 때만). 실패했을 때도 부른다."""
        if self.data is None:
            return
        left = [self.data / "output" / out["subfolder"] / out["filename"]] if out else []
        left += [self.data / "input" / n["inputs"][k] for n in graph.values() for t, k in (("LoadImage", "image"), ("LoadVideo", "file")) if n["class_type"] == t]
        for f in left:
            if f.resolve().is_relative_to(self.data.resolve()):
                f.unlink(missing_ok=True)


def _why(text: str) -> str:
    """ComfyUI 의 오류 응답에서 읽을 만한 한 줄."""
    try:
        d = json.loads(text)
        for n in (d.get("node_errors") or {}).values():
            for e in n.get("errors", []):
                return f"{n.get('class_type')}: {e.get('message')} {e.get('details', '')}"[:300]
        return str((d.get("error") or {}).get("message") or text)[:300]
    except (ValueError, AttributeError):
        return text[:200]


_started: subprocess.Popen | None = None                 # 이 프로그램이 켰고, 쓰고 나면 끌 서버
_kept: list[subprocess.Popen] = []                       # 켜 두라고 해서 그냥 둘 서버


def _ours(s: Server, data: Path) -> bool:
    d = s.stats()
    return bool(d) and str(data) in d["system"].get("argv", [])


def connect(log=print, keep: bool = False) -> Server:
    """켜져 있으면 그대로 쓰고, 아니면 켠다. keep=False 면 이 프로그램이 끝날 때 함께 끈다 (그래픽 메모리를 돌려줌)."""
    global _started
    if os.environ.get("WAN_URL"):
        s = Server(os.environ["WAN_URL"])
        if s.stats() is None:
            raise WanError(f"WAN_URL({s.base})에서 응답이 없습니다.")
        if not s.local:
            log(f"⚠ 사진이 이 PC 밖의 서버({s.base})로 전송됩니다.")
        return s
    c = config()
    if c is None:
        raise WanError("Wan 2.2 가 설치되어 있지 않습니다. review-reels 폴더의 install_wan.bat 을 실행하세요 (다른 운영체제는 python -m reels.wan_setup).")
    h, data = home(), Path(c["data"])
    s = Server(f"http://127.0.0.1:{PORT}")
    s.data, s.logfile = data, h / "server.log"
    if s.stats() is not None:
        if not _ours(s, data):
            raise WanError(f"{PORT}번 포트를 다른 ComfyUI 가 쓰고 있습니다. 그 프로그램을 닫고 다시 해 주세요.")
        return s
    log("Wan 2.2 켜는 중…")
    cmd = [c["python"], str(Path(c["comfy"]) / "main.py"), "--base-directory", str(data), "--listen", "127.0.0.1", "--port", str(PORT),
           "--disable-auto-launch", "--disable-all-custom-nodes", "--offline", "--disable-metadata", *c.get("args", [])]
    how = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}     # 창 없이, Ctrl+C 와 따로
    env = {**os.environ, "PYTHONUTF8": "1"}                # 윈도우에서 기록 파일의 글자가 깨져 멈추지 않게
    with open(s.logfile, "wb") as f:
        p = subprocess.Popen(cmd, cwd=c["comfy"], env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, **how)
    (h / "server.pid").write_text(str(p.pid))
    if not keep:
        _tie(p)
    t0 = time.time()
    while s.stats() is None:
        if p.poll() is not None or time.time() - t0 > 300:
            tail = [x for x in s.logfile.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()][-6:]
            _kill(p.pid)
            raise WanError("Wan 2.2 를 켜지 못했습니다.\n    " + "\n    ".join(tail))
        time.sleep(0.5)
    if keep:
        _kept.append(p)
    else:
        _started = p
    return s


_job = None


def _tie(p: subprocess.Popen) -> None:
    """윈도우에서 창을 닫아 이 프로그램이 갑자기 꺼져도 서버가 혼자 남아 그래픽 메모리를 차지하지 않게 함께 묶는다."""
    global _job
    if os.name != "nt":
        return
    import ctypes
    from ctypes import c_int64, c_size_t, c_uint32, c_uint64, c_void_p

    class Basic(ctypes.Structure):
        _fields_ = [("a", c_int64), ("b", c_int64), ("flags", c_uint32), ("c", c_size_t), ("d", c_size_t), ("e", c_uint32), ("f", c_size_t),
                    ("g", c_uint32), ("h", c_uint32)]

    class Limits(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", c_uint64 * 6), ("a", c_size_t), ("b", c_size_t), ("c", c_size_t), ("d", c_size_t)]

    k = ctypes.WinDLL("kernel32")
    k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = c_void_p, [c_void_p, c_void_p]
    k.SetInformationJobObject.argtypes = [c_void_p, ctypes.c_int, c_void_p, c_uint32]
    k.AssignProcessToJobObject.argtypes = [c_void_p, c_void_p]
    limits = Limits()
    limits.basic.flags = 0x2000                            # 묶음을 쥔 프로그램이 사라지면 안의 프로그램도 끈다
    _job = k.CreateJobObjectW(None, None)                  # 끝날 때까지 쥐고 있어야 한다
    if _job:
        k.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        k.AssignProcessToJobObject(_job, int(p._handle))


@atexit.register
def _off_at_exit() -> None:
    """이 프로그램이 켠 것만 끈다 (따로 켜 둔 것은 그대로)."""
    if _started is not None:
        stop(log=lambda *_: None)


_turn = threading.Lock()


@contextmanager
def session(log=print):
    """쓰는 동안만 켠다. 이미 켜져 있던 것은 그대로 두고, 우리가 켰으면 끝나고 꺼서 그래픽 메모리를 돌려준다. 한 번에 한 작업씩."""
    with _turn:
        s = connect(log)
        try:
            yield s
        finally:
            if _started is not None:
                stop(log=lambda *_: None)


def _kill(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def stop(log=print) -> bool:
    """이 도구가 켠 Wan 2.2 를 끈다. 다른 ComfyUI 는 건드리지 않는다."""
    global _started
    c = config()
    if c is None:
        return False
    f, s = home() / "server.pid", Server(f"http://127.0.0.1:{PORT}")
    if not f.exists() or not _ours(s, Path(c["data"])):
        f.unlink(missing_ok=True)
        log("켜져 있지 않습니다.")
        return False
    _kill(int(f.read_text()))
    for _ in range(40):
        if s.stats() is None:
            break
        time.sleep(0.25)
    if _started is not None:
        try:
            _started.wait(10)
        except subprocess.TimeoutExpired:
            _started.kill()
    _started = None
    f.unlink(missing_ok=True)
    log("껐습니다 (그래픽 메모리를 돌려줌).")
    return True


# ---------------------------------------------------------------- 작업 흐름 (ComfyUI 공식 템플릿 video_wan2_2_5B_ti2v · video_wan2_2_14B_i2v 와 같은 설정)

# 공식 부정 설명 그대로 + 나오면 안 되는 것(사람·손·새 물건·바뀐 글자)과 멈춘 카메라.
# '하지 말 것'은 여기에만 적는다. 만들 장면 설명에 '손 없음'이라고 썼더니 오히려 손이 나타났고, '정지한 장면'이라고 썼더니 카메라도 멈췄다 (시험에서 확인).
AVOID = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，"
         "画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走，"
         "人物，手，手臂，手指，新出现的物体，物体变形，文字变化，固定镜头，静止镜头")
STEPS = 20
FREEDOM = 0.5                          # 초안에서 얼마나 벗어나도 되나 (0 = 초안 그대로, 1 = 초안 무시)
FPS = {"5b": 24, "14b": 16}
STEP = {"5b": 32, "14b": 16}


def _n(kind: str, **inputs) -> dict:
    return {"class_type": kind, "inputs": inputs}


def _save(images: list, fps: int) -> dict:
    return {"video": _n("CreateVideo", images=images, fps=fps),
            "save": _n("SaveVideo", video=["video", 0], filename_prefix="review-reels/clip", **{
                "format": "mp4", "format.codec": "h264", "format.codec.encoding": "re-encode", "format.codec.encoding.crf": 12.0})}


def graph_5b(text: str, width: int, height: int, frames: int, seed: int, image: str = "", steps: int = STEPS, road: str = "") -> dict:
    """5B: 사진(image)이 있으면 그 사진에서 시작하고, 없으면 글만으로.

    road = 카메라가 갈 길을 대충 그린 초안 영상. 지시문만으로는 같은 사진도 할 때마다 멈춰 있거나, 갑자기 다른 장면이 되거나, 없던 과일과 손이
    나타났다. 초안을 반쯤 흐린 상태(FREEDOM)에서 시작하면 시킨 방향으로 끝까지 고르게 가면서, 원근은 Wan 이 고쳐 준다 (직접 시험해 정함).

    가속 파일(FastWan 3단계)은 쓰지 않는다. 글로 만들 때만 훈련된 것이라, 사진을 넣으면 색이 바뀌고 없던 것이 생기고
    카메라가 움직이지 않았다 (직접 시험한 사진 5장 모두). 크기도 704×1280 보다 작게 만들면 배경에 색 얼룩이 생긴다."""
    g = {"unet": _n("UNETLoader", unet_name=FILES["5b"].name, weight_dtype="default"),
         "clip": _n("CLIPLoader", clip_name=FILES["text"].name, type="wan", device="default"),
         "vae": _n("VAELoader", vae_name=FILES["5b_vae"].name),
         "pos": _n("CLIPTextEncode", text=text, clip=["clip", 0]),
         "neg": _n("CLIPTextEncode", text=AVOID, clip=["clip", 0]),
         "latent": _n("Wan22ImageToVideoLatent", vae=["vae", 0], width=width, height=height, length=frames, batch_size=1),
         "shift": _n("ModelSamplingSD3", model=["unet", 0], shift=8.0),
         "sample": _n("KSampler", model=["shift", 0], seed=seed, steps=steps, cfg=5.0, sampler_name="uni_pc", scheduler="simple",
                      positive=["pos", 0], negative=["neg", 0], latent_image=["latent", 0], denoise=1.0),
         "frames": _n("VAEDecode", samples=["sample", 0], vae=["vae", 0])}
    if image:
        g["photo"] = _n("LoadImage", image=image)
        g["latent"]["inputs"]["start_image"] = ["photo", 0]
    if road:
        g["road"] = _n("LoadVideo", file=road)
        g["views"] = _n("GetVideoComponents", video=["road", 0])
        g["rough"] = _n("VAEEncode", pixels=["views", 0], vae=["vae", 0])
        g["gap"] = _n("LatentSubtract", samples1=["rough", 0], samples2=["latent", 0])
        g["begin"] = _n("LatentAdd", samples1=["latent", 0], samples2=["gap", 0])      # 내용은 초안, '첫 장(사진)은 고정' 표시는 latent 것
        g["sample"]["inputs"].update(latent_image=["begin", 0], denoise=FREEDOM)
    return {**g, **_save(["frames", 0], FPS["5b"])}


def graph_14b(text: str, width: int, height: int, frames: int, seed: int, image: str) -> dict:
    """14B: 사진에서 시작하는 큰 모델. 앞 2단계는 high, 뒤 2단계는 low 모델 (LightX2V 4단계 가속)."""
    g = {"clip": _n("CLIPLoader", clip_name=FILES["text"].name, type="wan", device="default"),
         "vae": _n("VAELoader", vae_name=FILES["14b_vae"].name),
         "pos": _n("CLIPTextEncode", text=text, clip=["clip", 0]),
         "neg": _n("CLIPTextEncode", text=AVOID, clip=["clip", 0]),
         "photo": _n("LoadImage", image=image),
         "start": _n("WanImageToVideo", positive=["pos", 0], negative=["neg", 0], vae=["vae", 0], width=width, height=height, length=frames,
                     batch_size=1, start_image=["photo", 0])}
    for k in ("high", "low"):
        g[f"unet_{k}"] = _n("UNETLoader", unet_name=FILES[f"14b_{k}"].name, weight_dtype="default")
        g[f"fast_{k}"] = _n("LoraLoaderModelOnly", model=[f"unet_{k}", 0], lora_name=FILES[f"14b_fast_{k}"].name, strength_model=1.0)
        g[f"shift_{k}"] = _n("ModelSamplingSD3", model=[f"fast_{k}", 0], shift=5.0)
    same = dict(steps=4, cfg=1.0, sampler_name="euler", scheduler="simple", positive=["start", 0], negative=["start", 1])
    g["first"] = _n("KSamplerAdvanced", model=["shift_high", 0], add_noise="enable", noise_seed=seed, latent_image=["start", 2],
                    start_at_step=0, end_at_step=2, return_with_leftover_noise="enable", **same)
    g["sample"] = _n("KSamplerAdvanced", model=["shift_low", 0], add_noise="disable", noise_seed=0, latent_image=["first", 0],
                     start_at_step=2, end_at_step=4, return_with_leftover_noise="disable", **same)
    g["frames"] = _n("VAEDecode", samples=["sample", 0], vae=["vae", 0])
    return {**g, **_save(["frames", 0], FPS["14b"])}


def size_for(w: float, h: float, area: int, step: int = 32) -> tuple[int, int]:
    """비율이 비슷하고(3% 안) 되도록 큰 크기. 가로·세로는 step 의 배수."""
    r, best = w / h, None
    for a in range(step * 6, 1281, step):
        for b in range(step * 6, 1281, step):
            if a * b <= area:
                k = (max(0.03, abs(a / b / r - 1)), -a * b, abs(a / b / r - 1))
                if best is None or k < best[0]:
                    best = (k, a, b)
    return best[1], best[2]


def frames_for(seconds: float, model: str) -> int:
    """모델이 만들 수 있는 프레임 수 (4의 배수 + 1)."""
    n = max(17, int(round(seconds * FPS[model])))
    return min(121 if model == "5b" else 81, (n + 2) // 4 * 4 + 1)


# ---------------------------------------------------------------- 사진 → 영상, 글 → 영상

_SMOOTH = " Smooth gimbal footage, soft natural light, sharp details."
CAMERA = {
    "in": "Slow cinematic dolly in. The camera glides steadily forward and moves closer, the subject grows larger in the frame while the background "
          "falls away behind it, strong sense of depth." + _SMOOTH,
    "out": "Slow cinematic dolly out. The camera glides steadily backward and moves away, the subject becomes smaller in the frame while more of the "
           "background appears around it, strong sense of depth." + _SMOOTH,
    "left": "Slow cinematic tracking shot. The camera glides steadily sideways to the left, the subject in front slides across the background behind it, "
            "strong parallax and sense of depth." + _SMOOTH,
    "right": "Slow cinematic tracking shot. The camera glides steadily sideways to the right, the subject in front slides across the background behind it, "
             "strong parallax and sense of depth." + _SMOOTH,
    "up": "Slow cinematic crane shot. The camera rises steadily and looks down a little more at the subject, strong parallax and sense of depth." + _SMOOTH,
    "down": "Slow cinematic crane shot. The camera sinks steadily toward the level of the subject, strong parallax and sense of depth." + _SMOOTH,
}
AREA = {"5b": 704 * 1280, "14b": 720 * 1280}


def _png(im) -> bytes:
    b = io.BytesIO()
    im.convert("RGB").save(b, "PNG")
    return b.getvalue()


def photo_clip(im, camera: str = "in", *, text: str = "", seconds: float = 2.0, frames: int = 0, size: tuple[int, int] | None = None,
               model: str = "", steps: int = STEPS, seed: int = 7, road: bytes = b"", server: Server | None = None, log=print) -> bytes:
    """멈춘 사진(PIL)에서 시작하는 영상(mp4). road = 카메라 길을 그린 초안 영상(같은 크기·장수, 5B 로 만든다), text = 카메라 지시 대신 쓸 설명."""
    s = server or connect(log)
    have = s.models()
    model = model or ("14b" if "14b" in have and not road else "5b")
    if model not in have:
        raise WanError(f"Wan 2.2 {model.upper()} 모델이 없습니다. install_wan.bat 을 다시 실행해 주세요.")
    w, h = size or size_for(*im.size, AREA[model], STEP[model])
    n = frames or frames_for(seconds, model)
    prompt = text.strip() or CAMERA[camera]
    name = s.upload(_png(cover_crop(im, w, h)))
    make = graph_14b(prompt, w, h, n, seed, name) if model == "14b" else graph_5b(prompt, w, h, n, seed, name, steps, s.upload(road, "video/mp4") if road else "")
    return s.run(make, log)


def scene_clip(text: str, *, wide: bool = False, seconds: float = 4.0, seed: int = 7, server: Server | None = None, log=print) -> bytes:
    """글만으로 만드는 분위기 영상 (5B)."""
    s = server or connect(log)
    if "5b" not in s.models():
        raise WanError("글로 만드는 영상에는 5B 모델이 필요합니다. install_wan.bat 을 다시 실행해 주세요.")
    w, h = (1280, 704) if wide else (704, 1280)
    return s.run(graph_5b(text.strip(), w, h, frames_for(seconds, "5b"), seed), log)


def cover_crop(im, w: int, h: int):
    """가운데를 w×h 비율로 잘라 그 크기로."""
    from PIL import Image

    W, H = im.size
    k = max(w / W, h / H)
    cw, ch = w / k, h / k
    x, y = (W - cw) / 2, (H - ch) / 2
    return im.convert("RGB").resize((w, h), Image.LANCZOS, box=(x, y, x + cw, y + ch))


# ---------------------------------------------------------------- 명령

def status(log=print) -> bool:
    if os.environ.get("WAN_URL"):
        s = connect(log)
        log(f"Wan 2.2 (빌린 서버): {s.base} · 모델 {', '.join(m.upper() for m in s.models()) or '없음'}")
        log("⚠ 사진이 그 서버로 전송됩니다. 가족·아이가 나오는 사진에는 쓰지 마세요.")
        return True
    c = config()
    if c is None:
        log("Wan 2.2 가 설치되어 있지 않습니다. install_wan.bat 을 실행하세요 (다른 운영체제는 python -m reels.wan_setup).")
        return False
    s = Server(f"http://127.0.0.1:{PORT}")
    on = _ours(s, Path(c["data"]))
    if not c.get("tested"):
        log("⚠ 설치 끝의 시험 영상을 만들지 못했습니다. 릴스에는 아직 쓰지 않습니다. install_wan.bat 을 다시 실행해 주세요.")
    log(f"Wan 2.2 설치됨: {home()}\n  모델 {', '.join(m.upper() for m in c.get('models', []))} · {c.get('card', '')} · " + ("켜져 있음" if on else "꺼져 있음 (쓸 때 저절로 켜집니다)"))
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Wan 2.2 — 메인 AI 영상 도구 (무료 · 내 그래픽카드)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="설치됐는지, 켜져 있는지")
    sub.add_parser("start", help="켜 두기 (여러 번 쓸 때)")
    sub.add_parser("stop", help="끄기")
    p = sub.add_parser("move", help="멈춘 사진을 움직이는 영상으로")
    p.add_argument("photo", type=Path)
    p.add_argument("--camera", default="in", choices=list(CAMERA), help="다가가기 · 물러나기 · 왼쪽 · 오른쪽 · 위 · 아래")
    p.add_argument("--seconds", type=float, default=3.0)
    p.add_argument("--live", action="store_true", help="화면을 Wan 이 새로 그리게 (빛과 반사까지 자연스럽지만 화소가 바뀌므로 상품과 사람에는 쓰지 않기)")
    p.add_argument("--text", default="", help="--live 와 함께: 물결·김·나뭇잎이 어떻게 움직일지 (영어). 없으면 카메라만 움직임")
    q = sub.add_parser("scene", help="글로 분위기 영상 (상품이 나오지 않는 화면만)")
    q.add_argument("text", help="무엇이 어떻게 보이는지 (영어가 가장 정확함)")
    q.add_argument("--seconds", type=float, default=4.0)
    q.add_argument("--wide", action="store_true", help="가로 16:9")
    for x in (p, q):
        x.add_argument("-o", "--out", type=Path, required=True)
        x.add_argument("--seed", type=int, default=7, help="다른 결과를 원하면 숫자를 바꾸기")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "status":
            return 0 if status() else 1
        if a.cmd == "start":
            connect(keep=True)
            print("켜 두었습니다. 다 쓰면 python -m reels.wan stop")
        elif a.cmd == "stop":
            stop()
        else:
            from . import animate                          # 영상 처리까지 필요할 때만 읽는다

            if a.cmd == "move":
                animate.photo_to_clip(a.photo, a.out, a.camera, a.seconds, live=a.live, text=a.text, seed=a.seed)
            else:
                animate.text_to_clip(a.text, a.out, a.seconds, wide=a.wide, seed=a.seed)
            print(f"✅ {a.out}")
        return 0
    except (WanError, OSError) as e:
        print(f"[!] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
