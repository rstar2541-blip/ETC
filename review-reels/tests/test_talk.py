"""말하는 영상 컷편집: 말은 온전히 남기고 쉼·군말만 덜어 내는지, 계획표로 고칠 수 있는지, 검은 화면을 메우는지."""

import unittest

import numpy as np

from . import material as mt
from reels import edit, plan_talk
from reels.audio import decode, encode, frame_db
from reels.config import Canvas
from reels.media import prepare_media
from reels.speech import HOP, Listening, Sentence, Word
from reels.timeline import FPS, Shot

# (낱말, 시작, 끝, 빼는 이유). 문장 사이에 2초 쉼, 두 번째 문장에 군말
SAID = [[("안녕하세요", 0.5, 1.2, ""), ("김하나입니다", 1.3, 2.1, "")],
        [("음", 4.1, 4.5, "군말"), ("오늘은", 5.2, 5.7, ""), ("버터를", 5.8, 6.3, ""), ("소개할게요", 6.4, 7.2, "")],
        [("정말", 7.6, 8.0, ""), ("맛있어요", 8.1, 8.9, "")]]


def spoken(total: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    """낱말 자리에만 소리가 나는 목소리 흉내."""
    t = np.arange(int(total * 48000)) / 48000
    x = np.zeros_like(t)
    voiced = np.zeros(int(total / HOP), bool)
    for s in SAID:
        for _, a, b, _ in s:
            i, j = int(a * 48000), int(b * 48000)
            x[i:j] = 0.4 * np.sin(2 * np.pi * 180 * t[i:j]) * np.hanning(j - i) ** 0.2
            voiced[int(a / HOP): int(b / HOP)] = True
    return x.astype(np.float32), voiced


def listening() -> Listening:
    x, voiced = spoken()
    track = mt.folder() / "track.wav"
    encode(x, track)
    ss = [Sentence(0, [Word(*w) for w in s]) for s in SAID]
    return Listening(0, track, 10.0, voiced, frame_db(decode(track, 16000, 1), 16000, HOP)[: len(voiced)], ss, talk=5.0)


class Cutting(unittest.TestCase):
    def setUp(self):
        self.li = listening()
        self.pieces = plan_talk.cut_pieces(self.li.sentences, {0: self.li})

    def test_every_kept_word_survives_whole(self):
        for w in (w for s in self.li.sentences for w in s.kept):
            self.assertTrue(any(p.a <= w.start + 0.02 and w.end - 0.02 <= p.b for p in self.pieces), w.text)

    def test_filler_and_long_pause_are_gone(self):
        self.assertFalse(any(p.a < 4.45 and p.b > 4.15 for p in self.pieces))
        total = sum(p.frames for p in self.pieces) / FPS
        self.assertLess(total, 7.0)
        self.assertGreater(total, 5.0)

    def test_words_are_retimed_with_the_picture(self):
        words, breaks = plan_talk.spoken_words(self.pieces)
        self.assertEqual([w[0] for w in words], [w.text for s in self.li.sentences for w in s.kept])
        self.assertTrue(all(b[1] >= a[1] for a, b in zip(words, words[1:])))
        self.assertTrue(set(breaks) <= set(range(len(words))))

    def test_original_pace_keeps_pauses(self):
        kept = plan_talk.cut_pieces(self.li.sentences, {0: self.li}, pace=100.0)
        self.assertGreater(sum(p.frames for p in kept), sum(p.frames for p in self.pieces))


class Editing(unittest.TestCase):
    def test_typo_changes_caption_only(self):
        s = listening().sentences[0]
        edit.retext(s, "안녕하세요 김한나입니다")
        self.assertEqual([(w.text, w.start) for w in s.kept], [("안녕하세요", 0.5), ("김한나입니다", 1.3)])

    def test_removed_word_is_cut(self):
        s = listening().sentences[1]
        edit.retext(s, "오늘은 소개할게요")
        self.assertEqual([w.text for w in s.kept], ["오늘은", "소개할게요"])

    def test_plan_file_round_trip(self):
        m = prepare_media([mt.clip("talk.mp4", 3, 10.0, sound=spoken()[0])], mt.folder() / "talk", mt.quiet, {})
        li = listening()
        tl, _, pieces = plan_talk.build(li.sentences, {0: li}, m, title="버터", cv=Canvas(540, 960), log=mt.quiet)
        self.assertEqual(tl.problems(), [])
        d = edit.talk_plan(li.sentences, li.sentences, m, tl.shots, pieces, title="버터", pace="natural")
        d["sentences"][0]["keep"] = False                  # 첫 문장을 빼고
        d["sentences"][1], d["sentences"][2] = d["sentences"][2], d["sentences"][1]   # 나머지 순서를 바꾼다
        path = edit.save(mt.folder() / "edit.json", d)
        again = listening()
        order, _ = edit.apply_talk(edit.load(path), again.sentences, m, mt.quiet)
        self.assertEqual([s.text for s in order], ["정말 맛있어요", "오늘은 버터를 소개할게요"])


class BlackGap(unittest.TestCase):
    def test_gap_is_filled_by_neighbours(self):
        m = prepare_media([mt.clip("gap.mp4", 5, 4.0, black=(1.8, 2.3))], mt.folder() / "gap", mt.quiet, {})
        shots = [Shot(0, 0, 54, 0.0), Shot(0, 54, 15, 1.8), Shot(0, 69, 51, 2.3)]
        out, gone = plan_talk.fill_black(shots, m)
        self.assertAlmostEqual(gone, 0.5, delta=0.05)
        self.assertEqual(sum(s.frames for s in out), 120)  # 말소리와 어긋나지 않게 전체 길이는 그대로
        self.assertFalse(any(s.src_in < 2.25 and s.src_in + s.src_len > 1.85 for s in out))


if __name__ == "__main__":
    unittest.main()
