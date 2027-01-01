"""음악에 맞춘 몽타주에 현장 소리·말 자막·큰 글·멈춘 화면을 얹기, HDR 영상의 색 (그려서 만든 소재로만 시험한다)."""

import json
import shutil
import unittest

import cv2
import numpy as np

from . import material as mt
from reels import edit, ff, mix, plan_montage
from reels.audio import SR, decode
from reels.camera import View
from reels.compositor import plan_views, shot_frames
from reels.config import Canvas
from reels.fonts import find_font
from reels.media import prepare_media
from reels.phrase import Tok
from reels.qc import check_plan, stays
from reels.subtitles import build_captions, place_notes, write_ass
from reels.timeline import Caption, Clip

CV = Canvas()


def tone(seconds: float, hz: float = 900.0, level: float = 0.1) -> np.ndarray:
    return (level * np.sin(2 * np.pi * hz * np.arange(int(seconds * SR)) / SR)).astype(np.float32)


def strength(x: np.ndarray, hz: float) -> float:
    """소리 x 안에 hz 가 얼마나 큰가 (dB)."""
    x = x.mean(axis=1) if x.ndim == 2 else x
    f = np.abs(np.fft.rfft(x * np.hanning(len(x)))) / len(x)
    q = np.fft.rfftfreq(len(x), 1 / SR)
    return 20 * np.log10(float(f[(q > hz - 15) & (q < hz + 15)].max()) + 1e-9)


class LiveMontage(unittest.TestCase):
    """세 영상에 서로 다른 높이의 소리를 넣어 두고, 정한 컷의 소리만 나오는지 본다."""
    HZ = (700.0, 1100.0, 1700.0)

    @classmethod
    def setUpClass(cls):
        cls.paths = [mt.clip(f"live{i}.mp4", 40 + i, 6.0, sound=tone(6.0, hz)) for i, hz in enumerate(cls.HZ)]
        cls.media = prepare_media(cls.paths, mt.folder() / "live_work", mt.quiet)
        cls.music = str(mt.beat_music(20.0, 100.0))         # 100 BPM = 한 박 0.6초 = 18프레임

    def plan(self, rows, style="beat", **k):
        rows = edit.montage_shots({"shots": [{"clip": self.paths[c].name, **r} for c, r in rows]}, self.media, mt.quiet)
        return plan_montage.build(self.media, cv=CV, log=mt.quiet, chosen=rows, style=style, music=self.music if style == "beat" else "", **k)

    def test_only_the_picked_shot_is_heard_and_the_music_steps_back(self):
        tl = self.plan([(0, {"from": 1, "length": 2.4}), (1, {"from": 1, "length": 2.4, "sound": 1}), (2, {"from": 1, "length": 2.4}),
                        (0, {"from": 3, "length": 2.4})])
        self.assertEqual(tl.problems(), [])
        self.assertEqual([c.path for c in tl.sound], [str(self.media[1].path)])
        s, c = tl.shots[1], tl.sound[0]
        self.assertLess(s.t0 - c.at, 0.08)                   # 앞뒤로 다른 말(이름)이 새지 않게 바짝
        self.assertLess(c.at + c.length - s.t1, 0.08)
        out = mt.folder() / "live_mix.wav"
        mix.mix(tl, out, log=mt.quiet)
        x = decode(out, SR, 2)

        def part(a, b):
            return x[int(a * SR): int(b * SR)]

        inside, before, after = part(s.t0 + 0.4, s.t1 - 0.4), part(0.3, s.t0 - 0.4), part(tl.shots[2].t0 + 0.4, tl.shots[2].t1)
        self.assertGreater(strength(inside, 1100), strength(before, 1100) + 25)
        self.assertLess(max(strength(before, 700), strength(after, 1700)), strength(inside, 1100) - 25)
        for other in (before, after):                        # 음악의 화음(220Hz)이 그동안만 작아졌다가 돌아온다
            self.assertAlmostEqual(strength(other, 220) - strength(inside, 220), 9.0, delta=1.5)

    def test_a_shot_can_be_silenced(self):
        tl = self.plan([(0, {"from": 1, "length": 2}), (1, {"from": 1, "length": 2, "sound": 0}), (2, {"from": 1, "length": 2, "sound": 0.5})], "natural")
        self.assertEqual([c.path for c in tl.sound], [str(self.media[0].path), str(self.media[2].path)])

    def test_sound_that_plays_throughout_does_not_duck_the_music(self):
        whole = [Clip("x", 0.0, 0.0, 9.0, 1.0, 0.1, 0.1)]
        self.assertIsNone(mix.spotlight(whole, 10 * SR))
        self.assertIsNone(mix.spotlight([], 10 * SR))
        g = 20 * np.log10(mix.spotlight([Clip("x", 4.0, 0.0, 2.0, 1.0, 0.05, 0.05)], 10 * SR))
        self.assertAlmostEqual(float(g[5 * SR]), -9.0, delta=0.2)
        self.assertGreater(float(g[2 * SR]), -0.2)
        self.assertLess(float(np.abs(np.diff(g)).max()), 0.01)     # 뚝 끊기지 않고 부드럽게

    def test_said_words_become_captions_inside_their_shot(self):
        tl = self.plan([(0, {"from": 1, "length": 2.4, "say": [["하나", 0.2, 0.9], ["둘! 둘!", 1.5, 2.38]]}),
                        (1, {"from": 1, "length": 2.4, "say": "바다 위를 나는 커다란 갈매기 한 마리"}), (2, {"from": 1, "length": 2.4})])
        font = str(find_font(mt.quiet).file)
        caps = build_captions([Tok(*w) for w in tl.words], "9:16", font, tl.cuts(), tl.duration, breaks=tl.breaks, own=True)
        self.assertEqual([c.text for c in caps[:2]], ["하나", "둘! 둘!"])      # 적은 대로 한 자막
        self.assertGreater(len(caps), 3)                     # 긴 말은 나눈다
        self.assertEqual("".join(c.text for c in caps[2:]).replace(" ", ""), "바다위를나는커다란갈매기한마리")
        for c in caps:
            s = tl.shots[tl.shot_at(c.start + 0.01)]
            self.assertGreaterEqual(c.start, s.t0 - 1e-6)
            self.assertLessEqual(c.end, s.t1 + 1e-6, c.text)  # 다음 컷으로 넘어가지 않는다
        self.assertAlmostEqual(caps[0].start, 0.2, delta=0.1)

    def test_said_lines_can_be_written_loosely(self):
        said = plan_montage._said
        self.assertEqual(said({"say": "까꿍!"}, 2.0, mt.quiet), [("까꿍!", 0.12, 1.88)])
        self.assertEqual(said({"say": ["까꿍!", 0.5, 1.5]}, 2.0, mt.quiet), [("까꿍!", 0.5, 1.5)])      # 괄호를 한 겹만 쳤을 때
        self.assertEqual(said({"say": [["하나", 0.2, 0.9], ["둘", 1, 9]]}, 2.0, mt.quiet), [("하나", 0.2, 0.9), ("둘", 1.0, 2.0)])
        told = []
        self.assertEqual(said({"say": [["하나", "처음", 1], ["둘", 1, 2]]}, 2.0, told.append), [("둘", 1.0, 2.0)])
        self.assertEqual(len(told), 1)                       # 못 읽은 줄은 알려 준다
        self.assertEqual([said(r, 2.0, mt.quiet) for r in ({}, {"say": ""}, {"say": []}, {"say": None})], [[]] * 4)

    def test_countdown_stays_in_one_place(self):
        tl = self.plan([(0, {"from": 1, "length": 0.6, "big": "3"}), (1, {"from": 1, "length": 0.6, "big": "2"}), (2, {"from": 1, "length": 0.6, "big": "1"}),
                        (0, {"from": 3, "length": 3, "big": "새해!"}), (1, {"from": 3, "length": 2.4, "big": "이 정도면 성공!"})])
        big = [b for b in tl.badges if b.kind == "big"]
        self.assertEqual([b.text for b in big], ["3", "2", "1", "새해!", "이 정도면 성공!"])
        self.assertLess(big[3].end - big[3].start, 1.3)       # 잠깐만, 마지막 컷에서는 끝까지
        self.assertAlmostEqual(big[4].end, tl.duration, delta=0.05)

        def look_at(t):                                     # 얼굴이 위 → 가운데로 내려오는 화면
            m = np.zeros((48, 48), np.float32)
            m[(8 if t < 0.6 else 14):(20 if t < 0.6 else 31), 12:36] = 2.0
            return m

        place_notes(tl, [(0, 0, 1080, 1920)] * 5, look_at, "9:16", 1920)
        self.assertEqual(len({b.y["9:16"] for b in big[:3]}), 1)
        self.assertGreater(big[0].y["9:16"], 1250)            # 세 화면 모두에서 얼굴을 비킨 자리
        out = mt.folder() / "big.ass"
        write_ass(out, tl, "9:16", "Pretendard", "없는글꼴.ttf")
        self.assertEqual(sum(r"\bord12" in x for x in out.read_text(encoding="utf-8").splitlines()), 5)

    def test_big_text_never_lands_on_the_eyes(self):
        def spot(top: float, bottom: float, caption: bool = False) -> float:
            tl = self.plan([(0, {"from": 1, "length": 2.4, "big": "이 정도면 성공!"})])
            if caption:
                tl.captions = [Caption(0.5, 1.5, [[("말", 0.5, 1.5)]])]
                tl.caption_y["9:16"] = 1335
            face = np.zeros((48, 48), np.float32)
            face[int(top * 48): int(bottom * 48), 8:40] = 2.0
            place_notes(tl, [(0, 0, 1080, 1920)], lambda t: face, "9:16", 1920)
            return tl.badges[0].y["9:16"] / 1920

        self.assertAlmostEqual(spot(0.15, 0.45), 0.70, delta=0.01)        # 얼굴이 위쪽이면 늘 쓰는 아래 자리
        self.assertGreater(spot(0.22, 0.83), 0.75)                        # 얼굴이 화면을 채우면 눈·코에서 가장 먼 턱 아래
        self.assertLess(spot(0.55, 0.95), 0.40)                           # 얼굴이 아래쪽이면 위로
        self.assertGreater(abs(spot(0.15, 0.45, caption=True) * 1920 - 1335), 100)     # 말 자막과 겹치지 않는다

    def test_picture_can_stop_on_one_moment(self):
        rows = [(0, {"from": 1.0, "length": 1.2, "speed": 0.5}), (0, {"from": 1.6, "length": 2.4, "speed": 0, "big": "찰칵"}), (1, {"from": 1, "length": 1.2})]
        tl = self.plan(rows)
        s = tl.shots[1]
        self.assertEqual((s.speed, s.src_in, s.stabilize, s.move), (0.0, 1.6, False, "in"))
        self.assertEqual(tl.problems(), [])
        small = CV.scaled(0.25)
        view = plan_views(tl, self.media, small, {})[1]
        self.assertEqual(float(np.ptp(view.times)), 0.0)     # 끝까지 같은 순간
        frames = [f for k, f in enumerate(shot_frames(s, self.media[0], view, small)) if k in (0, 1, len(view.mats) - 1)]
        self.assertGreater(float(cv2.absdiff(frames[0], frames[-1]).mean()), 0.5)      # 그래도 천천히 다가간다
        again = edit.montage_plan(tl, self.media, "beat", title="")["shots"]
        self.assertEqual([r.get("speed") for r in again], [0.5, 0, None])
        self.assertEqual(again[1]["big"], "찰칵")

    def test_short_shot_lends_its_note_to_the_next_one(self):
        tl = self.plan([(0, {"from": 0.5, "length": 1.2, "text": "10분 뒤"}), (0, {"from": 3, "length": 2.4}), (1, {"from": 1, "length": 1.2, "text": "간식"}),
                        (2, {"from": 1, "length": 4.8, "title": "새해 인사"}), (1, {"from": 3, "length": 1.2})])
        a, b = [x for x in tl.badges if x.kind == "note"]
        self.assertAlmostEqual(a.end, tl.shots[1].t1, delta=0.1)      # 같은 영상이 이어지면 계속
        self.assertAlmostEqual(b.end, tl.shots[2].t1, delta=0.1)      # 다른 영상으로 바뀌면 거기서 끝
        title = next(x for x in tl.badges if x.kind == "title")
        self.assertAlmostEqual(title.end, tl.shots[3].t1, delta=0.01)   # 컷이 조금 남았을 때 제목만 먼저 사라지지 않는다

    def test_everything_written_survives_the_round_trip(self):
        row = {"clip": "live0.mp4", "from": 1.0, "length": 2.4, "sound": 1, "say": [["말", 0.2, 1.0]], "big": "1", "text": "글", "title": "장"}
        tl = self.plan([(0, {k: v for k, v in row.items() if k != "clip"}), (1, {"from": 1, "length": 2.4, "sound": 0})])
        again = json.loads(json.dumps(edit.montage_plan(tl, self.media, "beat", title="제목")))["shots"]
        self.assertEqual({k: again[0][k] for k in row}, row)
        self.assertEqual(again[1]["sound"], 0)

    def test_finished_video_has_the_voice_and_its_caption(self):
        from reels import Options
        from reels.studio import Studio

        rows = [{"clip": "live0.mp4", "from": 1, "length": 1.8}, {"clip": "live1.mp4", "from": 1, "length": 1.8, "sound": 1, "say": [["둘! 둘!", 0.3, 1.75]]},
                {"clip": "live2.mp4", "from": 1, "length": 1.8, "big": "끝"}]
        opt = Options.from_dict({"quality": "draft", "tts": "none", "bgm": self.music})
        st = Studio(mt.folder() / "live_out", self.paths, opt, name="소리 시험", log=mt.quiet,
                    edits={"mode": "montage", "style": "beat", "title": "소리 시험", "post_caption": "글", "hashtags": ["시험", "#릴스"], "shots": rows})
        res = st.render()
        self.assertEqual([f for f in res["qc"].get("findings", []) if f.get("level") == "fail"], [])
        a, b = st.timeline.shots[1].t0, st.timeline.shots[1].t1
        srt = res["srt"].read_text(encoding="utf-8")
        self.assertIn("둘! 둘!", srt)
        h, m, sec = srt.split(" --> ")[1].split()[0].replace(",", ".").split(":")
        self.assertLessEqual(int(h) * 3600 + int(m) * 60 + float(sec), b + 0.01)
        x = decode(res["video"], SR, 2)
        inside, outside = x[int((a + 0.3) * SR): int((b - 0.3) * SR)], x[int((b + 0.3) * SR): int((b + 1.3) * SR)]
        self.assertGreater(strength(inside, 1100), strength(outside, 1100) + 25)
        self.assertTrue(res["caption"].read_text(encoding="utf-8").strip().endswith("#시험 #릴스"))

    @classmethod
    def tearDownClass(cls):
        for d in ("live_work", "live_out"):
            shutil.rmtree(mt.folder() / d, ignore_errors=True)


class JumpCuts(unittest.TestCase):
    """같은 영상에서 떨어진 두 순간을 이어도, 카메라가 옮겨 갔으면 점프컷이 아니다."""

    @classmethod
    def setUpClass(cls):
        a, b = mt.clip("same_a.mp4", 61, 5.0), mt.clip("same_b.mp4", 62, 5.0)
        out = mt.folder() / "moved.mp4"
        if not out.exists():
            ff.run(["-i", str(a), "-i", str(b), "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v];[0:a][1:a]concat=n=2:v=0:a=1[a]",
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-c:a", "aac", str(out)])
        cls.media = prepare_media([out], mt.folder() / "jump_work", mt.quiet)

    def warned(self, second: float) -> bool:
        rows = [{"media": 0, "from": 1.0, "length": 1.5}, {"media": 0, "from": second, "length": 1.5}]
        tl = plan_montage.build(self.media, cv=CV, log=mt.quiet, chosen=rows, style="natural")
        view = View("fill", (0, 0, 1080, 1920), (540, 960), [], np.zeros(0), 1.0)
        return any("점프컷" in f["what"] for f in check_plan(tl, [view] * 2, self.media, "9:16", CV))

    def test_same_place_is_a_jump_cut(self):
        self.assertTrue(stays(self.media[0], 2.5, 3.4))
        self.assertTrue(self.warned(3.4))

    def test_another_place_is_not(self):
        self.assertFalse(stays(self.media[0], 2.5, 7.0))
        self.assertFalse(self.warned(7.0))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(mt.folder() / "jump_work", ignore_errors=True)


class HdrColor(unittest.TestCase):
    """폰 HDR 영상을 일반 화면 색으로 옮길 때 색조가 틀어지지 않는다."""

    @staticmethod
    def hlg(rgb709: np.ndarray, white: float = 203.0) -> np.ndarray:
        """보통 색(선형 BT.709, 흰 종이 = 1)을 HLG 신호로 찍은 것."""
        to2020 = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]])
        light = rgb709 @ to2020.T * white / 1000
        y = light @ np.array([0.2627, 0.6780, 0.0593])
        scene = light * np.maximum(y, 1e-9)[..., None] ** (-0.2 / 1.2)
        a, b, c = 0.17883277, 0.28466892, 0.55991073
        return np.where(scene <= 1 / 12, np.sqrt(3 * scene), a * np.log(np.maximum(12 * scene - b, 1e-9)) + c)

    def test_gray_stays_gray_and_brightness_keeps_its_order(self):
        for kind in ("hlg", "pq"):
            g = ff.hdr_to_sdr(np.repeat(np.linspace(0, 1, 41)[:, None], 3, axis=1), kind)
            self.assertLess(float(np.ptp(g, axis=1).max()), 0.004, kind)
            self.assertTrue((np.diff(g[:, 1]) >= -1e-9).all(), kind)
            self.assertLess(float(g[0].max()), 0.01)
            self.assertGreater(float(g[-1].min()), 0.99)

    def test_skin_keeps_its_hue_however_bright(self):
        skin = np.array([0.62, 0.36, 0.25])                  # 선형 빛의 살색
        for bright in (0.3, 0.7, 1.2, 2.0):
            out = ff.hdr_to_sdr(self.hlg(skin * bright)[None])[0] ** 2.4
            self.assertLess(float(out.max()), 0.999)          # 하얗게 날아가지 않는다
            np.testing.assert_allclose(out / out.sum(), skin / skin.sum(), atol=0.012, err_msg=str(bright))

    def test_hdr_clip_is_read_in_natural_color(self):
        skin = np.array([0.62, 0.36, 0.25]) * 0.8
        code = self.hlg(skin[None])[0]
        im = np.empty((240, 320, 3), np.uint16)
        im[:] = np.round(code * 65535)
        out = mt.folder() / "hdr_skin.mp4"
        ff.run(["-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", "320x240", "-r", "30", "-i", "pipe:0",
                "-vf", "scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le", "-c:v", "libx264", "-crf", "8", "-color_primaries", "bt2020",
                "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", "-color_range", "tv", str(out)], input=im.tobytes() * 15)
        info = ff.video_info(out)
        self.assertEqual(info.hdr, "hlg")
        with ff.FrameReader(out, info, 160, 120, 0.1, 0.2) as rd:
            got = rd.read()[40:80, 50:110].reshape(-1, 3).mean(axis=0)[::-1] / 255
        np.testing.assert_allclose(got, ff.hdr_to_sdr(code[None])[0], atol=0.02)
        lin = got ** 2.4
        np.testing.assert_allclose(lin / lin.sum(), skin / skin.sum(), atol=0.02)


if __name__ == "__main__":
    unittest.main()
