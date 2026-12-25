"""freefield 불러 쓰기: 진짜 서버와 같은 모양으로 답하는 가짜 서버로 로그인·기능 고르기·주고받기를 시험한다 (인터넷·그래픽카드 없이)."""

import io
import json
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

from . import material as mt
from reels import freefield as ff
from reels.audio import decode

ROOT = Path(__file__).resolve().parent.parent
KEY = "pass-word_1"


def app(id: str, needs=None, lite=None, tiers=None) -> dict:
    return {"id": id, "runnable": True, "needs": needs, "lite": lite, "vram": {"tiers": tiers or {}}}


class Fake(ThreadingHTTPServer):
    """freefield 의 웹 서버 흉내. 받은 것을 seen 에 남긴다."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.apps = {a["id"]: a for a in (
            app("music"), app("remove-bg"), app("upscale"), app("sfx", {"kind": "pack", "pack": "audio", "gb": 29.3}),
            app("camera-moves", None, {"pack": "video-wan-camera-lite", "needs": None},
                {"8": {"full": "no", "lite": "offload"}, "16": {"full": "no", "lite": "offload"}, "24": {"full": "fits", "lite": "offload"}}))}
        self.gb, self.seen, self.polls, self.fail, self.out_url = 16.0, [], 0, False, ""
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def say(self, status: int, body, kind="application/json", **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(data)), **headers}.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s: Fake = self.server
        if self.path == f"/?key={KEY}":
            return self.say(303, b"", Set_Cookie="ff_key=hash; Path=/; HttpOnly; Secure", Location="/")
        if "ff_key=hash" not in (self.headers.get("Cookie") or ""):
            return self.say(401, {"error": "this demo needs its passcode: open the link you were given"})
        if self.path == "/api/apps":
            return self.say(200, {"apps": list(s.apps.values())})
        if self.path.startswith("/api/gpu"):
            return self.say(200, {"always_on": True, "device": {"name": "RTX", "vram_total_gb": s.gb}})
        if self.path == "/api/history/run1":
            s.polls += 1
            done = s.polls > 1
            tool = s.seen[-1]["app"]
            name = {"music": "song.wav", "camera-moves": "v.mp4"}.get(tool, "a.png")
            return self.say(200, {"id": "run1", "status": ("failed" if s.fail else "succeeded") if done else "running", "progress": {"value": 0.5},
                                  "error": {"message": "out of memory"} if s.fail else None,
                                  "outputs": [{"file": name, "url": s.out_url or f"/api/history/run1/files/{name}"}] if done else []})
        if self.path.endswith(".wav"):
            return self.say(200, mt.beat_music(3.0).read_bytes(), "audio/wav")
        if "/files/" in self.path:
            b = io.BytesIO()
            Image.new("RGBA", (8, 8), (200, 10, 10, 0)).save(b, "PNG")
            return self.say(200, b.getvalue(), "image/png")
        self.say(404, {"error": "not found"})

    def do_POST(self):
        s: Fake = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        m = re.match(r"/api/apps/([\w-]+)/run\?variant=(\w+)$", self.path)
        s.polls = 0
        s.seen.append({"app": m[1], "variant": m[2], "raw": raw, "values": dict(re.findall(rb'name="(\w+)"\r\n\r\n(.*?)\r\n', raw, re.S))})
        self.say(202, {"id": "run1", "status": "starting", "outputs": []})


class Freefield(unittest.TestCase):
    def setUp(self):
        self.s = Fake()
        self.f = ff.Freefield(f"{self.s.url}/?key={KEY}")
        self.out = mt.folder() / "ff"
        patch = mock.patch.object(ff.time, "sleep", lambda *_: None)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)

    def make(self, tool, name, **k):
        return ff.make(tool, self.out / name, f=self.f, log=mt.quiet, **k)

    def test_music_is_saved_in_the_format_i_asked_for(self):
        p = self.make("music", "bgm.mp3", text="warm acoustic", seconds=3)
        self.assertGreater(len(decode(p, 16000, 1)), 16000)
        sent = self.s.seen[-1]
        self.assertEqual((sent["app"], sent["variant"], sent["values"][b"seconds"], sent["values"][b"lyrics"]), ("music", "full", b"10", b""))
        self.assertFalse(list(self.out.glob("*_raw*")))

    def test_photo_is_sent_without_its_name(self):
        photo = mt.photo("우리집_비밀.jpg", 7)
        p = self.make("cutout", "cut.png", photo=photo)
        with Image.open(p) as im:
            self.assertEqual(im.mode, "RGBA")
        raw = self.s.seen[-1]["raw"]
        self.assertIn(b'filename="input.png"', raw)
        self.assertNotIn("비밀".encode(), raw)

    def test_version_follows_the_card(self):
        self.assertEqual(self.f.ready("move"), ("lite", ""))    # 16GB: 전체 버전은 메모리 부족으로 실패한다
        self.s.gb = 24.0
        self.assertEqual(ff.Freefield(f"{self.s.url}/?key={KEY}").ready("move"), ("full", ""))
        self.s.apps["camera-moves"]["lite"]["needs"] = {"kind": "pack", "pack": "video-wan-camera-lite", "gb": 27.6}
        self.s.gb = 12.0
        version, why = ff.Freefield(f"{self.s.url}/?key={KEY}").ready("move")
        self.assertIsNone(version)
        self.assertIn("video-wan-camera-lite", why)

    def test_missing_model_says_what_to_download(self):
        with self.assertRaisesRegex(ff.FreefieldError, "'audio' 묶음.*29GB"):
            self.make("sound", "a.wav", text="rain")
        self.assertEqual(self.s.seen, [])

    def test_wrong_or_missing_passcode(self):
        for url in (f"{self.s.url}/?key=nope", self.s.url):
            with self.assertRaisesRegex(ff.FreefieldError, "암호"):
                ff.Freefield(url).apps()

    def test_failure_is_explained(self):
        self.s.fail = True
        with self.assertRaisesRegex(ff.FreefieldError, "out of memory"):
            self.make("cutout", "x.png", photo=mt.photo("c.jpg", 7))
        self.assertFalse((self.out / "x.png").exists())

    def test_never_follows_another_server(self):
        for bad in ("@evil.example/x", "//evil.example/x", "http://evil.example/x"):
            self.s.out_url = bad
            with self.assertRaisesRegex(ff.FreefieldError, "알 수 없는 주소"):
                self.make("cutout", "x.png", photo=mt.photo("c.jpg", 7))
        with self.assertRaisesRegex(ff.FreefieldError, "https"):
            ff.Freefield("http://203.0.113.9:3000/?key=x")

    def test_found_on_this_computer(self):
        port = self.s.server_address[1]
        with mock.patch.object(ff, "PORTS", range(port, port + 1)), mock.patch.object(ff, "_docker_key", lambda: KEY), \
                mock.patch.dict(ff.os.environ, {}, clear=False) as env:
            for k in ("FREEFIELD_URL", "FREEFIELD_KEY"):
                env.pop(k, None)
            self.assertEqual(ff.find(log=mt.quiet).base, self.s.url)
        with mock.patch.object(ff, "PORTS", range(1, 3)), mock.patch.dict(ff.os.environ, {"FREEFIELD_URL": ""}):
            with self.assertRaisesRegex(ff.FreefieldError, "install_freefield.bat"):
                ff.find(log=mt.quiet)

    def test_requests_are_checked_before_sending(self):
        with self.assertRaises(ff.FreefieldError):
            self.make("music", "a.wav", text=" ")
        with self.assertRaisesRegex(ff.FreefieldError, "png"):
            self.make("cutout", "a.jpg", photo=mt.photo("c.jpg", 7))
        with self.assertRaisesRegex(ff.FreefieldError, "파일이 없습니다"):
            self.make("upscale", "a.png", photo=Path("없음.jpg"))

    def test_video_size_keeps_the_photo_shape(self):
        for w, h in ((1080, 1920), (3024, 4032), (1000, 1000), (1920, 1080)):
            a, b = ff.best_size(w, h)
            self.assertLess(abs(a / b / (w / h) - 1), 0.04)


class NotAllowedInKorea(unittest.TestCase):
    """MiniMax H3 는 사용 허가가 한국을 제외한다: 기능에도 설치 목록에도 들어가지 않아야 한다."""

    def test_h3_is_neither_used_nor_installed(self):
        self.assertFalse({"h3-video", "h3-photo", "extend-video", "reshoot"} & {t.app for t in ff.TOOLS.values()})
        ps = (ROOT / "install_freefield.ps1").read_text(encoding="utf-8-sig")
        packs = re.findall(r"Id = '([\w-]+)'", ps)
        self.assertGreaterEqual(len(packs), 5)
        self.assertFalse([p for p in packs if "h3" in p])

    def test_installer_is_pinned_and_readable_on_korean_windows(self):
        raw = (ROOT / "install_freefield.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))      # Windows PowerShell 5.1 은 BOM 이 없으면 한글을 깨뜨린다
        self.assertRegex(raw.decode("utf-8-sig"), r"@sha256:[0-9a-f]{64}'")
        self.assertTrue((ROOT / "install_freefield.bat").read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
