"""처음부터 끝까지 만들어 보기 (초안 크기, 인터넷 없이)."""

import json
import unittest
from pathlib import Path

import numpy as np

from . import material as mt
from reels import Options, Project, ReviewInfo, ff
from reels.audio import decode
from reels.studio import Studio

DRAFT = {"quality": "draft", "tts": "none"}


def kicks(video: Path) -> np.ndarray:
    """완성본 소리에서 킥(110Hz 아래)이 시작되는 시각들. 엔진의 박자 찾기를 쓰지 않고 따로 잰다."""
    sr = 8000
    x = decode(video, sr, 1)
    f = np.fft.rfft(x)
    f[np.fft.rfftfreq(len(x), 1 / sr) > 110] = 0
    env = np.sqrt(np.convolve(np.fft.irfft(f, len(x)) ** 2, np.ones(80) / 80, mode="same"))
    up = np.flatnonzero((env[1:] >= 0.35 * env.max()) & (env[:-1] < 0.35 * env.max())) / sr
    return up[np.concatenate([[True], np.diff(up) > 0.3])]


def no_failures(case: unittest.TestCase, res: dict) -> None:
    bad = [f for f in res["qc"].get("findings", []) if f.get("level") == "fail"]
    case.assertEqual(bad, [])


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = mt.folder() / "review"
        media = [mt.clip("a.mp4", 1), mt.clip("b.mp4", 2), mt.photo("c.jpg", 7)]
        p = Project(cls.out, media, ReviewInfo(name="버터", category="food"), Options.from_dict({**DRAFT, "aspect": "both"}), log=mt.quiet)
        p.analyze()
        cls.script = p.make_script("# 버터 후기\n[1] 이 버터 정말 부드러워요 | 부드러움\n[2] 빵에 올리면 사르르 녹아요\n[3] 저장해 두고 꼭 드셔 보세요")
        cls.res = p.render(cls.script)

    def test_files_and_shape(self):
        for k in ("video", "srt", "vtt", "cover", "caption", "caption_youtube", "script", "publish", "contact", "report"):
            self.assertTrue(Path(self.res[k]).stat().st_size, k)
        for layout, size in (("9:16", (540, 960)), ("16:9", (960, 540))):
            v = ff.video_info(self.res["outputs"][layout]["video"])
            self.assertEqual((v.width, v.height), size)
            self.assertAlmostEqual(v.duration, self.res["duration"], delta=0.1)

    def test_publish_info(self):
        d = json.loads(self.res["publish"].read_text(encoding="utf-8"))
        for k in ("title", "caption", "hashtags", "video", "cover", "srt", "duration", "cover_ms", "outputs", "sponsored", "ai_voice", "qc"):
            self.assertIn(k, d)
        self.assertFalse(d["ai_voice"])

    def test_captions_follow_the_script(self):
        said = "".join(self.res["srt"].read_text(encoding="utf-8").split("\n"))
        for sc in self.script.scenes:
            for w in sc.narration.split():
                self.assertIn(w, said)

    def test_quality(self):
        no_failures(self, self.res)


class Montage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        media = [mt.clip("a.mp4", 1), mt.clip("b.mp4", 2), mt.photo("c.jpg", 7), mt.photo("d.jpg", 8)]
        cls.st = Studio(mt.folder() / "montage", media, Options.from_dict({**DRAFT, "bgm": str(mt.beat_music()), "fit_seconds": 9, "style": "beat"}),
                        name="봄 나들이", log=mt.quiet)
        cls.res = cls.st.render()

    def test_mode_and_title(self):
        self.assertEqual((self.res["mode"], self.res["title"]), ("montage", "봄 나들이"))
        self.assertAlmostEqual(self.res["duration"], 9.0, delta=1.5)

    def test_cuts_land_on_beats(self):
        cuts, hits = self.st.timeline.cuts(), kicks(self.res["video"])
        self.assertGreaterEqual(len(cuts), 3)
        self.assertGreater(len(hits), 10)
        for c in cuts:
            self.assertLess(float(np.abs(hits - c).min()), 0.07, f"컷 {c:.2f}초")

    def test_loudness(self):
        lufs, peak = ff.loudness(self.res["video"])
        self.assertAlmostEqual(lufs, -14.0, delta=1.0)
        self.assertLess(peak, -0.9)

    def test_edited_plan_is_followed(self):
        d = json.loads(json.dumps(self.st.draft))
        d["shots"] = d["shots"][:3][::-1]
        self.st.revise(edits=d)
        tl = self.st.plan()
        self.assertEqual([self.st.media[s.media].src.name for s in tl.shots], [r["clip"] for r in d["shots"]])
        self.assertEqual(tl.problems(), [])

    def test_quality(self):
        no_failures(self, self.res)


class Shorts(unittest.TestCase):
    def test_silent_long_clip(self):
        st = Studio(mt.folder() / "shorts", [mt.clip("long.mp4", 4, 14.0)],
                    Options.from_dict({**DRAFT, "mode": "shorts", "count": 1, "fit_seconds": 6}), log=mt.quiet)
        res = st.render()
        self.assertEqual(len(res["shorts"]), 1)
        d = res["shorts"][0]
        self.assertTrue(Path(d["video"]).exists() and Path(d["publish"]).exists())
        self.assertLessEqual(d["duration"], 7.0)
        self.assertGreater(len(decode(Path(d["video"]), 16000, 1)), 0)


if __name__ == "__main__":
    unittest.main()
