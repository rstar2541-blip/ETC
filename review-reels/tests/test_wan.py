"""Wan 2.2 연결: 요청이 올바른지, 움직임을 제대로 배우는지, 상품 화소가 그대로인지, 안 될 때도 릴스가 만들어지는지 (그래픽카드 없이)."""

import json
import os
import re
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from PIL import Image

from . import fake_comfy as fc
from . import material as mt
from reels import Options, animate, depth_move, ff, wan
from reels.config import Canvas  # noqa: F401
from reels.media import prepare_media
from reels.studio import Studio

ALL = tuple(f.name for f in wan.FILES.values())
FIVE = tuple(wan.FILES[k].name for k in wan.MODELS["5b"])
TESTS = Path(__file__).resolve().parent


def server(case: unittest.TestCase, models=FIVE) -> fc.Comfy:
    s = fc.Comfy(models=models).background()
    case.addCleanup(s.server_close)
    case.addCleanup(s.shutdown)
    small = {"5b": 352 * 640, "14b": 352 * 640}            # 시험은 작은 크기로 (진짜는 704×1280)
    for p in (mock.patch.dict(os.environ, {"WAN_URL": s.url}), mock.patch.dict(wan.AREA, small), mock.patch.object(animate, "AREA", 352 * 640),
              mock.patch.object(wan.time, "sleep", lambda *_: None)):
        p.start()
        case.addCleanup(p.stop)
    return s


def links(g: dict) -> set[str]:
    return {v[0] for n in g.values() for v in n["inputs"].values() if isinstance(v, list)}


class Requests(unittest.TestCase):
    def test_workflows_are_complete(self):
        for g in (wan.graph_5b("a", 704, 1280, 33, 1, "p.png"), wan.graph_5b("a", 704, 1280, 33, 1, "p.png", road="r.mp4"), wan.graph_5b("a", 1280, 704, 97, 1),
                  wan.graph_14b("a", 720, 1280, 41, 1, "p.png")):
            self.assertLessEqual(links(g), set(g))
            self.assertEqual(set(g) - links(g), {"save"})      # 쓰이지 않는 칸이 없다
            named = {v for n in g.values() for v in n["inputs"].values() if isinstance(v, str) and v.endswith(".safetensors")}
            self.assertTrue(named and named <= set(ALL))

    def test_sizes_the_models_accept(self):
        for w, h in ((1080, 1920), (1920, 1080), (3024, 4032), (1000, 1000), (4000, 1100)):
            for area, step in ((704 * 1280, 32), (720 * 1280, 16)):
                a, b = wan.size_for(w, h, area, step)
                self.assertEqual((a % step, b % step), (0, 0))
                self.assertLessEqual(a * b, area)
                self.assertGreater(a * b, min(area, 1280 ** 2 * h / w) * 0.6)
                self.assertLess(abs(a / b / (w / h) - 1), 0.09)
        self.assertEqual(wan.size_for(1080, 1920, 704 * 1280), (704, 1280))
        for m in ("5b", "14b"):
            for t in (0.2, 1, 2.5, 5, 60):
                self.assertEqual(wan.frames_for(t, m) % 4, 1)

    def test_photo_goes_without_its_name_and_the_clip_comes_back(self):
        s = server(self)
        with Image.open(mt.photo("우리집_비밀.jpg", 7)) as im:
            clip = wan.photo_clip(im, "in", size=(352, 640), frames=17, log=mt.quiet)
        self.assertEqual(clip, next(iter(s.clips.values())))
        self.assertRegex(next(iter(s.photos)), r"^[0-9a-f]{32}\.png$")

    def test_big_model_is_used_when_it_is_there(self):
        s = server(self, ALL)
        with Image.open(mt.photo("c.jpg", 7)) as im:
            wan.photo_clip(im, "in", frames=17, log=mt.quiet)
        self.assertTrue(any("14B" in str(n["inputs"].get("unet_name")) for n in s.graphs[0].values()))

    def test_failures_are_explained(self):
        s = server(self)
        im = Image.new("RGB", (640, 640))
        s.how = "memory"
        with self.assertRaisesRegex(wan.WanError, "그래픽 메모리가 모자랍니다"):
            wan.photo_clip(im, frames=17, log=mt.quiet)
        with self.assertRaisesRegex(wan.WanError, "bad link"):
            wan.connect().run({"a": {"class_type": "X", "inputs": {"b": ["없음", 0]}}}, mt.quiet)
        s.how = "hang"
        with self.assertRaisesRegex(wan.WanError, "끝나지 않아"):
            wan.connect().run(wan.graph_5b("a", 352, 640, 17, 1), mt.quiet, timeout=0.0)
        self.assertEqual(len(s.canceled), 1)               # 멈추라고 알려 그래픽카드가 계속 돌지 않게
        s.models = ()
        with self.assertRaisesRegex(wan.WanError, "모델이 없습니다"):
            wan.photo_clip(im, frames=17, log=mt.quiet)

    def test_photos_never_leave_in_the_clear(self):
        with self.assertRaisesRegex(wan.WanError, "https"):
            wan.Server("http://203.0.113.9:8188")
        wan.Server("https://203.0.113.9")


class LearnMotion(unittest.TestCase):
    """영상의 색이 바뀌고 없던 글자가 생겨도, 움직임만 정확히 배운다."""

    @classmethod
    def setUpClass(cls):
        cls.photo = mt.picture(3, 704, 1280)
        cls.small = cv2.resize(cls.photo, (352, 640), interpolation=cv2.INTER_AREA)
        cls.frames = fc.imagine(cls.small, 33)
        cls.m = depth_move.learn(cls.small, cls.frames)

    def check(self, m, most: float = 0.0025):
        """배운 움직임이 정해 준 카메라 움직임과 같은 모양인지 (가까운 곳이 더 많이)."""
        self.assertIsNotNone(m, depth_move.why())
        gh, gw = m.go.shape[:2]
        y, x = np.mgrid[0:gh, 0:gw].astype(np.float32)
        p = np.stack([x / (gw - 1), y / (gh - 1)], axis=2)
        true = fc.went(p, 1.0) - p
        k = float((m.go * true).sum() / (true * true).sum())             # 크기는 보기 좋게 맞춰 키우므로 비율로 견준다
        self.assertLess(float(np.linalg.norm(m.go / k - true, axis=2).mean()), most)
        self.assertGreater(k, 0.4)                                       # 앞부분만 썼으면 그만큼만 움직인다

    def test_near_moves_more_than_far(self):
        self.check(self.m)

    def test_things_the_ai_made_up_are_ignored(self):
        """진짜 모델은 없던 과일과 라벨을 상품에 얹고, 뒤쪽에서 화면이 무너졌다. 그래도 앞부분에서 카메라 움직임만 배운다."""
        bad = [f.copy() for f in self.frames]
        for i, f in enumerate(bad):
            if i > 6:
                cv2.circle(f, (230 - 2 * i, 200 + 3 * i), 34, (60, 170, 190), -1)
                cv2.ellipse(f, (150, 470), (70, 40), 0, 0, 360, (150, 120, 220), -1)
            if i > 25:
                f[:] = cv2.GaussianBlur(np.roll(f, 40 * (i - 25), axis=1), (0, 0), 9)
        m = depth_move.learn(self.small, bad)
        self.check(m, 0.004)
        self.assertLess(m.info["frames"], 28)

    def test_picture_is_made_of_the_photo(self):
        M = np.float64([[1, 0, 0], [0, 1, 0]])
        self.assertLess(float(np.abs(self.m.draw(self.photo, M, (704, 1280), 0.0).astype(int) - self.photo).mean()), 0.01)
        end = self.m.draw(self.photo, M, (704, 1280), 1.0)
        have, want = (np.percentile(a.reshape(-1, 3), [2, 25, 50, 75, 98], axis=0) for a in (end, self.photo))
        self.assertLess(float(np.abs(have - want).max()), 4)              # 색이 그대로 (AI 영상은 크게 다르다)
        self.assertGreater(float(np.abs(self.frames[-1].mean(axis=(0, 1)) - self.small.mean(axis=(0, 1))).max()), 8)

    def test_no_outside_of_the_photo_is_shown(self):
        out = depth_move.Motion(-self.m.go)                               # 물러나기: 바깥이 드러나는 움직임
        z = out.margin(np.float32([0, 1]))
        self.assertGreater(z, 1.01)
        self.assertLess(out.margin(np.float32([-0.4, 0.4])), z)
        edge = np.zeros((640, 352, 3), np.uint8)                          # 테두리 두 줄만 흰 사진: 바깥이 드러나면 흰색이 넓게 번진다
        edge[:2], edge[-2:], edge[:, :2], edge[:, -2:] = 255, 255, 255, 255
        c = np.float64([[z, 0, (1 - z) * 351 / 2], [0, z, (1 - z) * 639 / 2]])
        for u in (0.3, 0.7, 1.0):
            self.assertEqual(int((out.draw(edge, c, (352, 640), u)[5:-5, 5:-5] > 128).sum()), 0)
        shown = out.draw(edge, np.float64([[1, 0, 0], [0, 1, 0]]), (352, 640), 1.0)[5:-5, 5:-5]
        self.assertGreater(int((shown > 128).sum()), 1000)                # 확대하지 않으면 정말 드러난다

    def test_sideways_moves_keep_the_photo_in_the_middle(self):
        u = np.linspace(0, 1, 11)
        a = depth_move.Motion(self.m.go, "right").turns(u, 3.0)
        self.assertAlmostEqual(float(a[5]), 0.0, places=6)
        self.assertAlmostEqual(float(a[0]), -float(a[-1]), places=6)
        self.assertTrue(np.allclose(depth_move.Motion(self.m.go, "right").turns(u, 3.0, reverse=True), a[::-1]))
        self.assertEqual(float(depth_move.Motion(self.m.go, "in").turns(u, 3.0)[0]), 0.0)      # 다가가기는 사진 그대로에서 시작 (표지)

    def test_short_shots_move_less(self):
        self.assertLess(self.m.reach(0.8), self.m.reach(2.0))
        self.assertEqual(self.m.reach(20), 1.0)

    def test_untrustworthy_clips_are_refused(self):
        for frames, why in ((fc.imagine(self.small, 17, still=True), "거의 움직이지 않"), ([mt.picture(k, 352, 640) for k in range(40, 57)], "처음부터 사진과 달라")):
            self.assertIsNone(depth_move.learn(self.small, frames))
            self.assertRegex(depth_move.why(), why)
        flat = np.full((640, 352, 3), 128, np.uint8)
        self.assertIsNone(depth_move.learn(flat, [flat] * 9))

    def test_saved_motion_is_the_same(self):
        f = mt.folder() / "m.npz"
        self.m.camera = "right"
        self.m.save(f)
        again = depth_move.Motion.load(f)
        self.assertEqual(again.camera, "right")
        self.assertTrue(np.allclose(again.go, self.m.go))


class Road(unittest.TestCase):
    def test_road_starts_at_the_photo_and_goes_where_told(self):
        """초안의 첫 장은 사진 그대로이고, 카메라가 오른쪽으로 가면 화면 속 물건은 왼쪽으로 간다."""
        seen = cv2.resize(mt.picture(3, 704, 1280), (352, 640), interpolation=cv2.INTER_AREA)
        for camera, axis, sign in (("right", 0, -1), ("left", 0, 1), ("up", 1, 1), ("down", 1, -1)):
            frames, fps = animate.frames_of(animate.road_clip(seen, camera, 9))
            self.assertEqual((len(frames), fps, frames[0].shape), (9, 24, seen.shape))
            self.assertLess(float(np.abs(frames[0].astype(int) - seen).mean()), 3)
            m = depth_move.learn(seen, frames)
            self.assertIsNotNone(m, depth_move.why())
            self.assertGreater(sign * float(m.go[..., axis].mean()), 0.02)
        d = animate.rough_road("in", 352, 640).go
        self.assertTrue(d[-1, -1, 0] > 0 and d[-1, 0, 0] < 0 and d[-1, :, 1].min() > 0 and d[0, :, 1].max() < 0)


class InReels(unittest.TestCase):
    def media(self, *paths):
        out = mt.folder() / f"wan_{self.id().rsplit('.')[-1]}"
        return out, prepare_media(list(paths), out, mt.quiet)

    def test_montage_moves_photos_and_marks_ai(self):
        s = server(self)
        out = mt.folder() / "wan_montage"
        photos = [mt.photo("p1.jpg", 11), mt.photo("p2.jpg", 12)]
        said = []
        opt = Options.from_dict({"quality": "draft", "tts": "none", "mode": "montage", "fit_seconds": 3})
        st = Studio(out, photos, opt, name="시험 여행", log=said.append)
        st.render()
        self.assertEqual(len(s.graphs), 0)                                # 초안에서는 만들지 않는다 (빨라야 하니까)
        with mock.patch.object(animate, "FRAMES", 17), mock.patch.dict("reels.compositor.FINAL_ENC", {"final": ["-preset", "ultrafast", "-crf", "24"]}):
            st.revise(options=Options.from_dict({**opt.to_dict(), "quality": "final"}))
            res = st.render()
            self.assertEqual(len(s.graphs), 2)
            self.assertTrue(json.loads(res["publish"].read_text(encoding="utf-8"))["ai_motion"])
            self.assertEqual([f for f in res["qc"].get("findings", []) if f.get("level") == "fail"], [])
            self.assertTrue(any("사진 2장을 Wan 2.2 로" in x for x in said), said)
            v = ff.video_info(res["video"])
            self.assertEqual((v.width, v.height), (1080, 1920))
            self.assertEqual(animate.animate(st.timeline, st.media, out, make=False, log=mt.quiet), 2)   # 초안도 만들어 둔 움직임은 쓴다
            self.assertEqual(len(s.graphs), 2)
        self.assertEqual(animate.animate(st.timeline, st.media, out, use=False, log=mt.quiet), 0)
        self.assertFalse(st.timeline.ai_motion or any(m.motion for m in st.media))

    def plan(self, media):
        st = Studio(mt.folder() / "wan_plan", [m.src for m in media], Options.from_dict({"mode": "montage", "fit_seconds": 4, "tts": "none"}), log=mt.quiet)
        st.media = media
        return st.plan()

    def test_faces_are_left_alone_and_trouble_never_stops_the_reel(self):
        s = server(self)
        out, media = self.media(mt.photo("p1.jpg", 11), mt.photo("p2.jpg", 12))
        tl = self.plan(media)
        media[0].has_face = True
        said = []
        self.assertEqual(animate.animate(tl, media, out, log=said.append), 1)
        self.assertIsNone(media[0].motion)
        self.assertIn("사람 얼굴이 있는 1장은", said[-1])
        s.how, media[0].has_face = "memory", False
        self.assertEqual(animate.animate(tl, media, out, log=said.append), 1)
        self.assertTrue(any("그래픽 메모리가 모자랍니다" in x for x in said))

    def test_a_still_result_is_not_made_again(self):
        s = server(self)
        s.how = "still"
        out, media = self.media(mt.photo("p4.jpg", 14))
        tl, said = self.plan(media), []
        for _ in range(2):
            self.assertEqual(animate.animate(tl, media, out, log=said.append), 0)
        self.assertEqual([g["sample"]["inputs"]["seed"] for g in s.graphs], list(animate.SEEDS))      # 다르게 몇 번 더 해 보고, 다음 렌더에서는 또 만들지 않는다
        self.assertTrue(any("확대·이동으로 둡니다" in x for x in said))

    def test_nothing_changes_without_wan(self):
        out, media = self.media(mt.photo("p1.jpg", 11))
        said = []
        with mock.patch.dict(os.environ, {"WAN_URL": "", "WAN_HOME": str(mt.folder() / "없음")}):
            self.assertFalse(wan.available())
            self.assertEqual(animate.animate(self.plan(media), media, out, log=said.append), 0)
        self.assertEqual(said, [])

    def test_one_photo_or_words_to_a_clip(self):
        server(self)
        photo = mt.photo("p1.jpg", 11)
        with mock.patch.object(animate, "FRAMES", 17):
            a = animate.photo_to_clip(photo, mt.folder() / "move.mp4", "in", 1.0, log=mt.quiet)
        v = ff.video_info(a)
        self.assertEqual((v.width, v.height, v.fps, v.ai), (900, 1200, 30, True))
        b = animate.photo_to_clip(photo, mt.folder() / "live.mp4", "in", 0.7, live=True, log=mt.quiet)
        frames, fps = animate.frames_of(b.read_bytes())
        self.assertEqual(fps, 24)
        want = cv2.resize(cv2.imread(str(photo)), frames[0].shape[1::-1]).mean(axis=(0, 1))
        self.assertLess(float(np.abs(frames[-1].mean(axis=(0, 1)) - want).max()), 4)      # AI 가 바꾼 색을 되돌린다
        with mock.patch.object(animate.vision, "find_faces", lambda *_: [(0.1, 0.1, 0.3, 0.3)]):
            with self.assertRaisesRegex(wan.WanError, "사람 얼굴"):
                animate.photo_to_clip(photo, mt.folder() / "no.mp4", live=True, log=mt.quiet)
        self.assertTrue(ff.video_info(animate.text_to_clip("steam over a mug", mt.folder() / "scene.mp4", 1.0, wide=True, log=mt.quiet)).ai)


class Installed(unittest.TestCase):
    """설치된 ComfyUI 를 켜고 끄기 (가짜 main.py 를 진짜처럼 실행한다)."""

    def setUp(self):
        with socket.socket() as k:
            k.bind(("127.0.0.1", 0))
            port = k.getsockname()[1]
        self.home = mt.folder() / f"wan_home_{port}"
        comfy, self.data = self.home / "ComfyUI", self.home / "data"
        comfy.mkdir(parents=True)
        self.data.mkdir()
        (comfy / "main.py").write_text(f"import sys, runpy\nsys.path.insert(0, {str(TESTS.parent)!r})\nrunpy.run_path({str(TESTS / 'fake_comfy.py')!r}, run_name='__main__')\n",
                                       encoding="utf-8")
        (self.home / "wan.json").write_text(json.dumps({"python": sys.executable, "comfy": str(comfy), "data": str(self.data), "args": [], "models": ["5b"], "tested": True}))
        for p in (mock.patch.dict(os.environ, {"WAN_HOME": str(self.home), "WAN_URL": ""}), mock.patch.object(wan, "PORT", port)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: wan.stop(log=mt.quiet))

    def test_on_only_while_needed(self):
        self.assertTrue(wan.available())
        with wan.session(mt.quiet) as s:
            self.assertIsNotNone(s.stats())
        self.assertIsNone(s.stats())
        self.assertFalse((self.home / "server.pid").exists())

    def test_used_only_after_the_trial_worked(self):
        f = self.home / "wan.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "tested": False}))
        self.assertFalse(wan.available())
        said = []
        wan.status(said.append)
        self.assertIn("다시 실행", said[0])

    def test_kept_on_when_i_started_it(self):
        s = wan.connect(mt.quiet, keep=True)
        with wan.session(mt.quiet):
            pass
        self.assertIsNotNone(s.stats())
        self.assertTrue(wan.stop(log=mt.quiet))
        self.assertIsNone(s.stats())
        self.assertFalse(wan.stop(log=mt.quiet))

    def test_leaving_the_program_stops_only_its_own(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from reels import wan; wan.PORT = int(sys.argv[2])\n"
                "with wan.session(print): pass\nwan.connect(print, keep=sys.argv[3] == 'keep')")
        for how, alive in (("mine", False), ("keep", True)):
            subprocess.run([sys.executable, "-c", code, str(TESTS.parent), str(wan.PORT), how], check=True, capture_output=True, timeout=60)
            self.assertEqual(wan.Server(f"http://127.0.0.1:{wan.PORT}").stats() is not None, alive)
        subprocess.run([sys.executable, "-c", code.split("wan.connect")[0], str(TESTS.parent), str(wan.PORT)], check=True, capture_output=True, timeout=60)
        self.assertIsNotNone(wan.Server(f"http://127.0.0.1:{wan.PORT}").stats())      # 켜 둔 것을 빌려 쓰고 끝나도 그대로 있다

    def test_someone_elses_comfyui_is_not_touched(self):
        other = fc.Comfy(wan.PORT, argv=["main.py", "--base-directory", "/somewhere"]).background()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        with self.assertRaisesRegex(wan.WanError, "다른 ComfyUI"):
            wan.connect(mt.quiet)
        self.assertFalse(wan.stop(log=mt.quiet))
        self.assertIsNotNone(wan.Server(other.url).stats())

    def test_why_it_did_not_start(self):
        (self.home / "ComfyUI" / "main.py").write_text("raise SystemExit('torch_cuda.dll 을 찾을 수 없음')", encoding="utf-8")
        with self.assertRaisesRegex(wan.WanError, "torch_cuda.dll"):
            wan.connect(mt.quiet)

    def test_leftovers_are_cleaned(self):
        for f in ("input/abc.png", "output/review-reels/x.mp4", "input/내것.png"):
            (self.data / f).parent.mkdir(parents=True, exist_ok=True)
            (self.data / f).write_bytes(b"x")
        s = wan.Server("http://127.0.0.1:1")
        s.data = self.data
        (self.data / "input/길.mp4").write_bytes(b"x")
        s._tidy({"photo": {"class_type": "LoadImage", "inputs": {"image": "abc.png"}}, "road": {"class_type": "LoadVideo", "inputs": {"file": "길.mp4"}}}, {"filename": "x.mp4", "subfolder": "review-reels", "type": "output"})
        self.assertEqual(sorted(p.name for p in self.data.rglob("*") if p.is_file()), ["내것.png"])
        (self.data.parent / "밖.png").write_bytes(b"x")
        s._tidy({"photo": {"class_type": "LoadImage", "inputs": {"image": "../../밖.png"}}}, {})
        self.assertTrue((self.data.parent / "밖.png").exists())


class Files(unittest.TestCase):
    def test_every_file_is_pinned_and_free_for_ads(self):
        for f in wan.FILES.values():
            self.assertRegex(f.url, r"^https://huggingface\.co/[\w./-]+/resolve/[0-9a-f]{40}/")
            self.assertRegex(f.sha256, r"^[0-9a-f]{64}$")
            self.assertTrue(f.url.endswith("/" + f.name))
            self.assertIsNone(re.search(r"turbo|h3", f.name, re.I))       # 비상업용이거나 한국에서 쓸 수 없는 모델
        self.assertRegex(wan.COMFY_COMMIT, r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
