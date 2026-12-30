"""Wan 2.2 설치: PC 판단, 끊겨도 이어받기, 지문 확인, 지우기, 윈도우 실행 파일 (아무것도 설치하지 않는다)."""

import base64
import hashlib
import io
import os
import re
import sys
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from . import material as mt
from reels import wan, wan_setup as ws

ROOT = Path(__file__).resolve().parent.parent


def card(name="GeForce RTX 4070", gb=12.0, driver="591.44", arch=8.9) -> ws.Card:
    return ws.Card(0, name, gb, driver, arch)


class ThisComputer(unittest.TestCase):
    def test_reading_the_card(self):
        text = "0, NVIDIA GeForce GTX 1650, 4096, 591.44, 7.5\n1, NVIDIA GeForce RTX 4090, 24564, 591.44, 8.9\n"
        a, b = ws.read_cards(text)
        self.assertEqual((a.index, a.name, round(a.gb), a.arch), (1, "GeForce RTX 4090", 24, 8.9))
        self.assertEqual(b.index, 0)
        self.assertEqual(ws.read_cards("No devices were found\n"), [])
        self.assertEqual(ws.read_cards("0, NVIDIA RTX, [N/A], 591.44, [N/A]\n")[0].gb, 0.0)

    def test_who_can_install(self):
        for c, ram, why in ((None, 32, "찾지 못했습니다"), (card("GeForce GTX 1080 Ti", 11, arch=6.1), 32, "지원하지 않는 세대"), (card(gb=6), 32, "8GB 이상"),
                            (card(), 8, "16GB 이상"), (card(driver="566.36"), 32, "580 이상")):
            with self.assertRaisesRegex(wan.WanError, why):
                ws.judge(c, ram)
        self.assertEqual(ws.judge(card(), 32), (["5b"], []))
        self.assertIn("느려질", ws.judge(card(gb=8), 16)[1][0])
        self.assertIn("--big", ws.judge(card("GeForce RTX 4090", 24), 64)[1][0])
        self.assertEqual(ws.judge(card("GeForce RTX 4090", 24), 64, True), (["5b", "14b"], []))
        self.assertIn("24GB", ws.judge(card(), 32, True)[1][0])

    def test_shared_files_are_downloaded_once(self):
        both = ws.files_of(["5b", "14b"])
        self.assertEqual(len(both), len({f.name for f in both}))
        self.assertLess(sum(f.size for f in ws.files_of(["5b"])), 20e9)

    def test_folder_must_be_plain_letters(self):
        with self.assertRaisesRegex(wan.WanError, "영어"):
            ws.pick_folder(1, str(mt.folder() / "완"))


class Web(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, data: bytes):
        super().__init__(("127.0.0.1", 0), Handler)
        self.data, self.asked, self.cut_after = data, [], None
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        s: Web = self.server
        a, b = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
        s.asked.append(a)
        body = s.data[a: b + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if s.cut_after is not None and len(s.asked) > s.cut_after:     # 인터넷이 끊긴 것처럼
            body = body[: len(body) // 2]
        self.wfile.write(body)


class Download(unittest.TestCase):
    def setUp(self):
        self.data = np.random.default_rng(0).integers(0, 256, 1_000_003, np.uint8).tobytes()
        self.s = Web(self.data)
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)
        self.to = mt.folder() / f"dl_{self.id().rsplit('.')[-1]}" / "model.safetensors"
        for p in (mock.patch.object(ws, "PIECE", 100_000), mock.patch.object(ws, "PAUSE", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.file = wan.File("vae", "model.safetensors", f"http://127.0.0.1:{self.s.server_address[1]}/m", len(self.data), hashlib.sha256(self.data).hexdigest())

    def get(self, f=None):
        with redirect_stdout(io.StringIO()):
            ws.download(f or self.file, self.to)

    def test_pieces_make_the_whole_file(self):
        self.get()
        self.assertEqual(self.to.read_bytes(), self.data)
        self.assertEqual(sorted(p.name for p in self.to.parent.iterdir()), ["model.safetensors"])
        asked = len(self.s.asked)
        self.get()                                         # 다 받은 파일은 다시 받지 않는다
        self.assertEqual(len(self.s.asked), asked)

    def test_resumes_after_the_line_drops(self):
        self.s.cut_after = 5
        with self.assertRaisesRegex(wan.WanError, "이어서 받습니다"):
            self.get()
        self.assertFalse(self.to.exists())
        self.s.cut_after, self.s.asked[:] = None, []
        self.get()
        self.assertEqual(self.to.read_bytes(), self.data)
        self.assertLessEqual(len(self.s.asked), 11 - 3)    # 받아 둔 조각은 다시 받지 않는다

    def test_a_changed_file_is_never_used(self):
        bad = wan.File("vae", self.file.name, self.file.url, self.file.size, "0" * 64)
        with self.assertRaisesRegex(wan.WanError, "원래 파일과 다릅니다"):
            self.get(bad)
        self.assertEqual(list(self.to.parent.iterdir()), [])


class Remove(unittest.TestCase):
    def test_only_what_we_installed(self):
        h = mt.folder() / "wan_remove"
        for f in ("venv/a", "data/models/vae/b", "wan.json", "programs.txt", "내 사진.jpg"):
            (h / f).parent.mkdir(parents=True, exist_ok=True)
            (h / f).write_text("x")
        spot = mt.folder() / "pointer"
        spot.write_text(str(h))
        with mock.patch.object(wan, "POINTER", spot), mock.patch.dict(os.environ, {"WAN_HOME": str(h)}), redirect_stdout(io.StringIO()):
            with mock.patch("builtins.input", lambda *_: "n"):
                self.assertFalse(ws.remove(h))
            self.assertTrue((h / "venv/a").exists())
            self.assertTrue(ws.remove(h, yes=True))
        self.assertEqual([p.name for p in h.iterdir()], ["내 사진.jpg"])
        self.assertFalse(spot.exists())


class Launcher(unittest.TestCase):
    def test_check_downloads_nothing(self):
        with mock.patch.object(ws, "cards", lambda: [card()]), mock.patch.object(ws, "ram_gb", lambda: 32.0), mock.patch.object(ws, "_free_gb", lambda _: 500.0), \
                mock.patch.object(ws, "install", side_effect=AssertionError), mock.patch.object(sys, "argv", ["x", "--check"]), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ws.main(), 0)
        self.assertIn("설치할 수 있는 PC", out.getvalue())
        self.assertIn("RTX 4070", out.getvalue())

    def test_windows_file(self):
        raw = (ROOT / "install_wan.bat").read_bytes()
        self.assertIn(b"reels.wan_setup %*", raw)
        self.assertTrue(raw.isascii())                     # cmd 는 UTF-8 한글이 섞인 배치 파일을 잘못 읽을 때가 있다
        said = [base64.b64decode(x).decode("utf-8") for x in re.findall(rb'call :say "([\w+/=]+)"', raw)]
        self.assertEqual(len(said), 2)
        self.assertTrue(all(re.search("[가-힣]", x) for x in said), said)

    def test_package_list_can_be_read_on_korean_windows(self):
        """한글 설명이 있는 목록을 pip 이 cp949 로 읽다가 멈추지 않게, 첫 줄에 글자 방식을 적어 둔다 (한국어 윈도우 환경에서 확인한 문제)."""
        self.assertRegex((ROOT / "requirements.txt").read_bytes().splitlines()[0], rb"^#.*coding[:=]\s*utf-8")

    def test_the_test_picture_is_drawn_here(self):
        self.assertEqual(ws.sample_photo().size, (704, 1280))


if __name__ == "__main__":
    unittest.main()
