"""컷 모음에 내레이션 얹기(tell)·도장·따라가는 구도·이 영상에 맞춰 쓴 음악, 고른 얼굴만 남기고 가리기 (그려서 만든 소재로만 시험한다)."""

import json
import shutil
import unittest
from unittest import mock

import cv2
import numpy as np

from . import material as mt
from .test_live import strength, tone
from reels import edit, ff, mix, narration, plan_montage, preview, privacy
from reels.audio import SR, decode, encode
from reels.camera import choose_region, plan_view
from reels.config import Canvas
from reels.fonts import find_font
from reels.media import prepare_media
from reels.narration import Line, Take
from reels.phrase import Tok
from reels.subtitles import build_captions, place_notes, write_ass
from reels.timeline import Clip, Timeline

CV = Canvas()
SAY = ["저는 단골 고양이입니다.", "할 일은 하나.", "이 가게 문을 지켜보는 것.", "여기까지입니다."]


def take_of(texts=tuple(SAY), each=(1.9, 1.0, 1.7, 0.9), gap=0.3) -> Take:
    """문장마다 1300Hz 소리가 나는 가짜 내레이션 (인터넷 없이)."""
    out, lines, t = [], [], 0.1
    for text, d in zip(texts, each):
        ws = text.split()
        lines.append(Line(t, t + d, [(t + d * i / len(ws), t + d * (i + 1) / len(ws), w) for i, w in enumerate(ws)]))
        t += d + gap
    x = np.zeros(int((t + 0.2) * SR), np.float32)
    for ln in lines:
        a, b = int(ln.start * SR), int(ln.end * SR)
        x[a:b] = tone((b - a + 9) / SR, 1300.0, 0.2)[: b - a]
    return Take(x, lines)


class Story(unittest.TestCase):
    """세 영상에 서로 다른 높이의 소리를 넣어 두고, 그 위에 내레이션을 얹는다."""
    HZ = (700.0, 1100.0, 1700.0)

    @classmethod
    def setUpClass(cls):
        cls.paths = [mt.clip(f"story{i}.mp4", 70 + i, 8.0, sound=tone(8.0, hz)) for i, hz in enumerate(cls.HZ)]
        cls.media = prepare_media(cls.paths, mt.folder() / "story_work", mt.quiet)
        cls.music = str(mt.beat_music(40.0, 100.0))         # 100 BPM = 한 박 0.6초
        cls.take = take_of()
        cls.voice = str(mt.folder() / "story_voice.wav")
        encode(cls.take.audio, cls.voice)

    def plan(self, rows, music=True, log=mt.quiet, **k):
        rows = edit.montage_shots({"shots": [{"clip": self.paths[c].name, **r} for c, r in rows]}, self.media, mt.quiet)
        return plan_montage.build(self.media, cv=CV, log=log, chosen=rows, style="beat", music=self.music if music else "", take=self.take,
                                  voice=self.voice, **k)

    ROWS = [(0, {"from": 0.5, "tell": SAY[0]}), (1, {"from": 1, "length": 1.8, "sound": 1, "say": [["어서 와!", 0.3, 1.2]]}), (0, {"from": 3, "tell": SAY[1]}),
            (1, {"from": 3, "tell": SAY[2], "length": 1.0}), (2, {"from": 1, "length": 0.6, "sound": 0.3}), (2, {"from": 3, "tell": SAY[3], "length": 4.0})]

    def test_shots_last_as_long_as_their_line(self):
        tl = self.plan(self.ROWS)
        self.assertEqual(tl.problems(), [])
        s, v = tl.shots, tl.voice
        self.assertEqual(len(v), 4)
        self.assertLess(s[0].frames / 30, 1.9 + 0.9)          # 길이를 안 적으면 말에 딱 맞춘다
        for clip, (a, z), line in zip(v, ((0, 0), (2, 2), (3, 4), (5, 5)), self.take.lines):
            start, end = s[a].t0, s[z].t1                     # 적은 길이가 짧으면(3·4번) 말이 끝날 때까지 늘린다
            self.assertGreater(clip.at, start)
            self.assertLess(clip.at + 0.05 + line.end - line.start, end)
        self.assertGreaterEqual(s[5].frames / 30, 3.95)       # 넉넉히 적은 길이는 줄이지 않는다
        for x in s[1:]:                                      # 컷은 반 박(0.3초) 자리에 떨어진다
            self.assertAlmostEqual(x.t0 / 0.3, round(x.t0 / 0.3), delta=0.12)

    def test_line_is_over_before_a_shot_we_want_to_hear(self):
        tl = self.plan(self.ROWS)
        end = tl.voice[0].at + tl.voice[0].length
        self.assertLessEqual(end, tl.shots[1].t0 + 0.02)
        out = mt.folder() / "story_mix.wav"
        mix.mix(tl, out, 0.25, tl._beats, log=mt.quiet)
        x = decode(out, SR, 2)

        def part(i):
            return x[int((tl.shots[i].t0 + 0.35) * SR): int((tl.shots[i].t1 - 0.35) * SR)]

        self.assertGreater(strength(part(1), 1100), strength(part(1), 1300) + 25)     # 살린 컷: 현장 소리만
        self.assertGreater(strength(part(0), 1300), strength(part(0), 1100) + 25)     # 말하는 컷: 내레이션만
        quiet = strength(part(0), 220)                       # 음악은 말할 때 가장 작고, 현장 소리를 들려줄 때도 물러난다
        rest = strength(x[int((tl.shots[5].t0 + 2.2) * SR): int((tl.shots[5].t0 + 3.2) * SR)], 220)
        self.assertGreater(rest, quiet + 5)
        self.assertGreater(rest, strength(part(1), 220) + 2.5)

    def test_two_kinds_of_captions(self):
        tl = self.plan(self.ROWS)
        self.assertEqual([" ".join(w[0] for w in tl.words[a:b]) for a, b in zip(tl.breaks, [*tl.breaks[1:], len(tl.words)])],
                         [SAY[0], "어서 와!", *SAY[1:]])           # 시간 순서대로
        self.assertEqual([tl.words[k][0] for k in tl.said], ["어서"])
        font = str(find_font(mt.quiet).file)
        tl.captions = build_captions([Tok(*w) for w in tl.words], "9:16", font, tl.cuts(), tl.duration, breaks=tl.breaks, own=set(tl.said))
        self.assertEqual(tl.problems(), [])
        self.assertEqual([c.text for c in tl.captions if c.live], ["어서 와!"])
        for c in tl.captions:
            word = next(w for w in tl.words if abs(w[1] - c.words[0][1]) < 1e-6)
            self.assertLess(abs(c.start - word[1]), 0.15, c.text)        # 말과 함께 뜬다
        again = Timeline.from_dict(json.loads(json.dumps(tl.to_dict())))
        self.assertEqual([c.live for c in again.captions], [c.live for c in tl.captions])
        out = mt.folder() / "story.ass"
        write_ass(out, tl, "9:16", "Pretendard", font)
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(sum("&H00FFE6B4&" in x for x in lines), 1)      # 현장 말만 하늘색, 낱말을 따라가지 않는다

    def test_without_narration_nothing_changes(self):
        rows = [(0, {"from": 1, "length": 2.4}), (1, {"from": 1, "length": 1.8, "say": "어서 와!"})]
        tl = self.plan(rows)
        self.assertEqual(tl.voice, [])
        self.assertEqual([round(s.frames / 30, 2) for s in tl.shots], [2.4, 1.8])
        caps = build_captions([Tok(*w) for w in tl.words], "9:16", str(find_font(mt.quiet).file), tl.cuts(), tl.duration, breaks=tl.breaks, own=set(tl.said))
        self.assertEqual([c.live for c in caps], [False])    # 말 자막뿐이면 늘 쓰던 모양 그대로

    def test_beat_never_cuts_the_words_we_want_to_hear(self):
        for lead in ({"from": 0.5, "length": 2.4}, {"from": 0.5, "tell": SAY[1]}):       # 내레이션이 없을 때와 있을 때
            for n in range(10, 24):                          # 살린 말이 컷 끝나기 0.1초 전에 끝난다
                long = n / 10
                rows = [(0, dict(lead)), (1, {"from": 1, "length": long, "sound": 1, "say": [["어서 와!", 0.2, round(long - 0.1, 2)]]}),
                        (2, {"from": 1, "length": 2.4})]
                tl = self.plan(rows)
                got = tl.shots[1].frames / 30
                self.assertGreaterEqual(got, long - 0.1 - 0.02, (lead, long))           # 박자에 맞춘다고 말끝을 자르지 않는다
                self.assertLessEqual(got, long + 0.32, (lead, long))
                self.assertEqual(tl.problems(), [])
        tl = self.plan([(0, {"from": 0.5, "length": 2.4}), (1, {"from": 1, "length": 2.0}), (2, {"from": 1, "length": 2.4})])
        self.assertAlmostEqual(tl.shots[1].frames / 30, 1.8, delta=0.04)                # 살릴 말이 없으면 가까운 박자로

    def test_chapter_title_leaves_with_its_shot(self):
        def until(length):
            tl = self.plan([(0, {"from": 0.5, "length": 2.4}), (1, {"from": 1, "length": length, "title": "둘째 날\n바닷가"}), (2, {"from": 1, "length": 6.0})])
            b = next(b for b in tl.badges if b.kind == "title")
            return b.end - tl.shots[1].t0, tl.shots[1].frames / 30

        end, shot = until(2.4)                               # 읽을 만큼 보였으면 컷과 함께 사라진다 (다음 컷의 얼굴을 가리지 않게)
        self.assertAlmostEqual(end, shot, delta=0.04)
        end, shot = until(1.2)                               # 짧은 컷이면 다음 컷까지 이어서 읽을 시간을 준다
        self.assertAlmostEqual(end, 3.2, delta=0.04)
        end, shot = until(4.2)                               # 같은 컷이 조금 남았으면 끝까지
        self.assertAlmostEqual(end, shot, delta=0.04)

    def test_framing_can_be_checked_before_rendering(self):
        rows = [(c, {**r, **({"title": "둘째 날\n바닷가"} if i == 2 else {})}) for i, (c, r) in enumerate(self.ROWS)] + [(1, {"from": 5, "length": 0.6})] * 8
        tl = self.plan(rows)
        box = mt.folder() / "boards"
        box.mkdir(exist_ok=True)
        (box / "plan_9.jpg").write_bytes(b"old")              # 지난번 그림은 치운다
        boards = preview.storyboard(tl, self.media, Canvas(), box)
        self.assertEqual([b.name for b in boards], ["plan_1.jpg", "plan_2.jpg"])         # 한 장에 컷 12개
        self.assertEqual(sorted(p.name for p in box.glob("plan_*.jpg")), ["plan_1.jpg", "plan_2.jpg"])
        im = cv2.imread(str(boards[0]))
        self.assertEqual(im.shape[:2], (4 * 480, 3 * (3 * 270 + 6)))
        yellow = lambda a: float(((a[..., 2] > 170) & (a[..., 1] > 130) & (a[..., 0] < 120)).mean(axis=1).max())     # noqa: E731
        blue = lambda a: float(((a[..., 0] > 190) & (a[..., 1] > 140) & (a[..., 2] < 130)).mean(axis=1).max())       # noqa: E731
        first, third = im[:480, :270], im[:480, 2 * 816 + 270: 2 * 816 + 540]      # 컷마다 처음·가운데·끝
        self.assertGreater(yellow(first[300:360]), 0.5)       # 자막 자리
        self.assertLess(blue(first[40:110]), 0.2)
        self.assertGreater(blue(third[40:110]), 0.5)          # 제목은 뜨는 컷에만
        still = preview.frame_at(tl.shots[0], self.media[0], preview.plan_views(tl, self.media, Canvas().scaled(0.25), {})[0], Canvas().scaled(0.25),
                                 int(tl.shots[0].frames * 0.5))
        self.assertLess(float(cv2.absdiff(still[120:280], im[120:280, 270:540]).mean()), 9)           # 실제로 잘리는 화면 그대로

    def test_plan_file_keeps_the_lines_and_stays_elastic(self):
        rows = [(c, dict(r)) for c, r in self.ROWS]
        rows[0][1]["speak"] = "저는, 단골 고양이입니다."
        tl = self.plan(rows)
        d = json.loads(json.dumps(edit.montage_plan(tl, self.media, "beat", title="제목"), ensure_ascii=False))
        got = d["shots"]
        self.assertEqual([r.get("tell") for r in got], [r.get("tell") for _, r in self.ROWS])
        self.assertEqual(got[0]["speak"], "저는, 단골 고양이입니다.")
        self.assertNotIn("length", got[0])                   # 말에 맞춘 컷은 숫자를 적지 않아, 문장을 고치면 길이도 다시 맞춰진다
        self.assertIn("내레이션에 맞춤", got[0]["why"])
        self.assertIn("length", got[5])
        again = plan_montage.build(self.media, cv=CV, log=mt.quiet, chosen=edit.montage_shots(d, self.media, mt.quiet), style="beat", music=self.music,
                                   take=self.take, voice=self.voice)
        self.assertEqual([s.frames for s in again.shots], [s.frames for s in tl.shots])

    def test_stamp_lands_when_the_line_ends(self):
        tl = self.plan([(0, {"from": 1, "tell": SAY[0], "stamp": "출근"}), (1, {"from": 1, "tell": SAY[1]}), (2, {"from": 1, "tell": SAY[2]}), (0, {"from": 4, "tell": SAY[3]})])
        b = next(x for x in tl.badges if x.kind == "stamp")
        self.assertAlmostEqual(b.start, tl.voice[0].at + 0.05 + 1.9, delta=0.06)
        self.assertGreater(b.end - b.start, 0.8)             # 찍힌 도장을 볼 시간
        face = np.zeros((48, 48), np.float32)
        face[10:26, 26:46] = 2.0                             # 얼굴이 오른쪽 위
        tl.caption_y["9:16"] = 1335
        place_notes(tl, [(0, 0, 1080, 1920)] * 4, lambda t: face, "9:16", 1920)
        x, y = b.x["9:16"] / 1080, b.y["9:16"] / 1920
        self.assertTrue(x < 0.5 or y > 0.6, (x, y))
        self.assertGreater(abs(b.y["9:16"] - 1335), 150)      # 자막과도 겹치지 않는다
        out = mt.folder() / "stamp.ass"
        write_ass(out, tl, "9:16", "Pretendard", str(find_font(mt.quiet).file))
        self.assertEqual(sum(r"\frz11" in x for x in out.read_text(encoding="utf-8").splitlines()), 3)      # 흰 종이·테두리·글자
        tl.voice, tl.music, tl.sound = [], None, []
        mix.mix(tl, mt.folder() / "stamp.wav", log=mt.quiet)
        x = np.abs(decode(mt.folder() / "stamp.wav", SR, 1))
        self.assertAlmostEqual(float(np.flatnonzero(x > 0.05)[0]) / SR, b.start, delta=0.03)      # '쿵' 소리가 함께 난다

    def test_music_written_for_the_video_is_left_alone(self):
        click = np.zeros(20 * SR, np.float32)
        for t in (1.0, 3.35, 5.0):
            click[int(t * SR): int(t * SR) + 480] = 0.5
        path = mt.folder() / "score.wav"
        encode(click, path)
        rows = [(0, {"from": 1, "length": 1.37}), (1, {"from": 1, "length": 2.11}), (2, {"from": 1, "length": 2.9})]
        rows = edit.montage_shots({"shots": [{"clip": self.paths[c].name, **r} for c, r in rows]}, self.media, mt.quiet)
        tl = plan_montage.build(self.media, cv=CV, log=mt.quiet, chosen=rows, style="beat", music=str(path), music_from=0.5)
        self.assertEqual([s.frames for s in tl.shots], [41, 63, 87])          # 컷을 박자로 옮기지 않는다
        mix.mix(tl, mt.folder() / "score_mix.wav", log=mt.quiet)
        x = np.abs(decode(mt.folder() / "score_mix.wav", SR, 1))
        hits = [float(np.flatnonzero(x[int((t - 0.2) * SR): int((t + 0.2) * SR)] > 0.1)[0]) / SR + t - 0.2 for t in (0.5, 2.85, 4.5)]
        np.testing.assert_allclose(hits, (0.5, 2.85, 4.5), atol=0.01)        # 0.5초부터 그대로

    def test_camera_follows_the_path(self):
        rows = edit.montage_shots({"shots": [{"clip": self.paths[0].name, "from": 1, "length": 2.0, "zoom": 2.0, "move": "hold",
                                              "focus": [[0, 0.3, 0.7], [0.8, 0.3, 0.7], [1.5, 0.6, 0.35]]}]}, self.media, mt.quiet)
        tl = plan_montage.build(self.media, cv=CV, log=mt.quiet, chosen=rows, style="natural")
        v, m = plan_view(tl.shots[0], self.media[0], CV, 0, 0), self.media[0]
        for k, (x, y) in ((0, (0.3, 0.7)), (20, (0.3, 0.7)), (len(v.mats) - 1, (0.6, 0.35))):
            p = v.mats[k] @ np.array([x * v.dec[0], y * v.dec[1], 1.0])
            self.assertLess(abs(p[0] / CV.w - 0.5) + abs(p[1] / CV.h - 0.45), 0.09, (k, p))
        self.assertEqual(Timeline.from_dict(json.loads(json.dumps(tl.to_dict()))).shots[0].focus, tl.shots[0].focus)
        told = []
        self.assertIsNone(plan_montage._looking([[0, "왼쪽", 1]], told.append))
        self.assertEqual(len(told), 1)
        self.assertEqual(m.aspect, 540 / 960)

    def test_tall_video_can_sit_in_a_lower_window(self):
        m = self.media[0]
        self.assertEqual(choose_region(m, m.map_over(), [], CV, "auto")[0], "fill")
        mode, (x, y, w, h) = choose_region(m, m.map_over(), [], CV, "fit:0.56")
        self.assertEqual((mode, x, w), ("fit", 0, 1080))
        self.assertAlmostEqual(h / 1920, 0.56, delta=0.01)
        self.assertLess(y + h / 2, 960)                      # 자막 자리가 남게 가운데보다 조금 위
        self.assertEqual(choose_region(m, m.map_over(), [], CV, "fit")[0], "fill")

    def test_story_from_plan_to_finished_video(self):
        from reels import Options
        from reels.studio import Studio

        async def fake(text, voice, rate, path):              # 인터넷 대신: 낱말마다 0.4초
            words = [(0.1 + 0.4 * i, 0.45 + 0.4 * i, w) for i, w in enumerate(text.split())]
            encode(tone(words[-1][1] + 0.3, 1300.0, 0.2), path.with_suffix(".wav"))
            ff.run(["-i", str(path.with_suffix(".wav")), str(path)])
            return words

        rows = [{"clip": "story0.mp4", "from": 1, "length": 0.6, "tell": "저는 이 가게의 단골 고양이입니다."}, {"clip": "story2.mp4", "from": 4},
                {"clip": "story1.mp4", "from": 1, "length": 1.8, "sound": 1}, {"clip": "story2.mp4", "from": 1, "tell": "내일 또 오겠습니다.", "stamp": "출근"}]
        out = mt.folder() / "story_out"
        st = Studio(out, self.paths, Options.from_dict({"quality": "draft", "bgm": self.music}), name="이야기 시험", log=mt.quiet,
                    edits={"mode": "montage", "style": "beat", "title": "이야기", "shots": rows})
        with mock.patch("reels.tts._edge_one", fake):
            res = st.render()
        self.assertEqual([f for o in res["qc"]["outputs"].values() for f in o["findings"] if f["level"] == "fail"], [])
        d = json.loads((out / "publish.json").read_text(encoding="utf-8"))
        self.assertTrue(d["ai_voice"])                       # 올릴 때 AI 표시가 붙는다
        self.assertAlmostEqual(d["duration"], ff.video_info(res["video"]).duration, delta=0.1)
        srt = res["srt"].read_text(encoding="utf-8")
        self.assertIn("단골 고양이입니다.", srt)
        clock = lambda x: sum(float(v) * k for v, k in zip(x.replace(",", ".").split(":"), (3600, 60, 1)))  # noqa: E731
        spans = [tuple(map(clock, x.split(" --> "))) for x in srt.splitlines() if " --> " in x]
        cut = st.timeline.shots[0].t1
        self.assertTrue(any(u < cut - 0.05 and v > cut + 0.2 for u, v in spans), (cut, spans))      # 내레이션 자막은 말하는 동안 컷이 바뀌어도 이어진다
        self.assertEqual([r.get("tell") for r in json.loads((out / "edit.json").read_text(encoding="utf-8"))["shots"]], [r.get("tell") for r in rows])

    @classmethod
    def tearDownClass(cls):
        for d in ("story_work", "story_out"):
            shutil.rmtree(mt.folder() / d, ignore_errors=True)


class SameVoiceAgain(unittest.TestCase):
    def test_same_script_is_not_downloaded_twice(self):
        calls = []

        async def fake(text, voice, rate, path):
            calls.append(text)
            encode(tone(3.0, 400.0), path.with_suffix(".wav"))
            ff.run(["-i", str(path.with_suffix(".wav")), str(path)])
            return [(0.2 + 0.4 * i, 0.5 + 0.4 * i, w) for i, w in enumerate(text.split())]

        work = mt.folder() / "voice_cache"
        work.mkdir(exist_ok=True)
        with mock.patch("reels.tts._edge_one", fake):
            a = narration._one_take(["하나 둘.", "셋 넷."], "v", 0, work, mt.quiet)
            b = narration._one_take(["하나 둘.", "셋 넷."], "v", 0, work, mt.quiet)
            self.assertEqual(len(calls), 1)
            self.assertEqual(a[1:], b[1:])
            narration._one_take(["하나 둘.", "셋 다섯."], "v", 0, work, mt.quiet)
            narration._one_take(["하나 둘.", "셋 다섯."], "v", 10, work, mt.quiet)
        self.assertEqual(len(calls), 3)                      # 말이나 빠르기가 바뀌면 새로 읽는다


class KeepOneFace(unittest.TestCase):
    """남길 얼굴만 빼고 가린다. 얼굴 찾기(검출기)는 정해 둔 자리로 대신한다."""
    W, H, N, FPS = 640, 360, 60, 30.0

    def boxes(self):
        out = []
        for i in range(self.N):
            a = (100 + i, 120, 60, 70)                       # 천천히 걷는 아이 (남길 얼굴)
            b = (300, 100, 64, 72)                           # 앉아 있는 아이
            c = (430, 200, 50, 60)
            row = [b, a] if i % 2 else [a, b]                # 찾는 순서가 뒤섞여도
            if not 20 <= i < 40:
                row.append(c)                                # 잠깐 고개를 돌렸다
            out.append(row)
        return out

    def test_people_are_followed_through_a_turned_head(self):
        tracks = privacy.follow(self.boxes(), self.FPS)
        self.assertEqual(len(tracks), 3)
        self.assertEqual(sorted(len(t.at) for t in tracks), [40, 60, 60])
        x, y, s = next(t for t in tracks if len(t.at) == 40).where(30)
        self.assertEqual((round(x), round(y), round(s)), (455, 230, 60))

    def test_only_the_named_face_stays(self):
        src, dst = mt.clip("faces.mp4", 80, self.N / 30, w=self.W, h=self.H), mt.folder() / "faces_hidden.mp4"
        with mock.patch.object(privacy, "_detect_all", lambda p: (self.boxes(), self.FPS, self.W, self.H)):
            res = privacy.hide_faces(src, dst, keep=["0.2,0.43@0"], scale=1.5, log=mt.quiet)
            self.assertEqual((res["people"], res["kept"]), (3, 1))
            with self.assertRaisesRegex(ValueError, "얼굴을 찾지 못했습니다"):       # 엉뚱한 사람을 남기지 않는다
                privacy.hide_faces(src, dst, keep=["0.9,0.9@0"], log=mt.quiet)
        a, b = cv2.VideoCapture(str(src)), cv2.VideoCapture(str(dst))
        colors = lambda im, x, y, w, h: len(np.unique(im[y + 8: y + h - 8, x + 8: x + w - 8].reshape(-1, 3).astype(int) // 12, axis=0))  # noqa: E731
        for i in range(self.N):
            p, q = a.read()[1], b.read()[1]
            if i in (5, 30, 55):
                near = float(cv2.absdiff(p[130:180, 110 + i: 150 + i], q[130:180, 110 + i: 150 + i]).mean())
                self.assertLess(near, 6.0, i)                # 남길 얼굴은 그대로
                side = float(cv2.absdiff(p[145:165, 168 + i: 180 + i], q[145:165, 168 + i: 180 + i]).mean())
                self.assertLess(side, 6.0, i)                # 그 둘레(머리카락·귀)도 뭉개지 않는다
                for box in ((300, 100, 64, 72), (430, 200, 50, 60)):             # 고개를 돌린 동안(30)에도 가려져 있다
                    self.assertLess(colors(q, *box), 0.6 * colors(p, *box), (i, box))

    def test_hidden_spot_moves_with_the_camera(self):
        """카메라가 옆으로 도는 영상: 못 찾은 동안 같은 화면 자리를 가리면 엉뚱한 곳이 뭉개진다."""
        w, h, n, step = 480, 360, 75, 4
        big = mt.picture(91, w + step * n + 20, h)
        src, dst = mt.folder() / "pan.mp4", mt.folder() / "pan_hidden.mp4"
        ff.run(["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "30", "-i", "pipe:0", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
                "-pix_fmt", "yuv420p", str(src)], input=np.stack([big[:, i * step: i * step + w] for i in range(n)]).tobytes())
        move = privacy.camera_drift(src, w, h, mt.quiet)
        x, y, s = move((300.0, 150.0, 50.0), 20, 50)
        self.assertAlmostEqual(x, 300 - 30 * step, delta=12)
        self.assertAlmostEqual(y, 150, delta=6)
        self.assertAlmostEqual(s, 50, delta=3)
        # 30~44번 프레임에서만 보인 얼굴과, 내내 보이는 남길 얼굴
        found = [[(60, 220, 60, 70)] + ([(300 - (i - 30) * step, 100, 50, 60)] if 30 <= i < 45 else []) for i in range(n)]
        with mock.patch.object(privacy, "_detect_all", lambda p: (found, 30.0, w, h)):
            res = privacy.hide_faces(src, dst, keep=["0.19,0.7@0"], scale=1.4, fill_all=True, log=mt.quiet)
        self.assertEqual((res["people"], res["kept"]), (2, 1))
        a, b = cv2.VideoCapture(str(src)), cv2.VideoCapture(str(dst))
        for i in range(n):
            p, q = a.read()[1], b.read()[1]
            if i in (5, 60):
                d = cv2.absdiff(p, q).mean(axis=2)
                x = 325 - (i - 30) * step                     # 그 사람이 지금 있을 자리
                self.assertGreater(float(d[110:150, x - 15: x + 15].mean()), 4.0, i)
                self.assertLess(float(d[110:150, 325 - 10: 325 + 10].mean()), 2.5, i)        # 처음 본 화면 자리는 이제 다른 곳이다

    def test_places_are_read_or_refused(self):
        self.assertEqual(privacy.points_of(["0.4,0.6@2.5", " .5 , 1 ", (0.1, 0.2)]), [(0.4, 0.6, 2.5), (0.5, 1.0, 0.0), (0.1, 0.2, 0.0)])
        for bad in ("왼쪽 아이", "40,60", "0.5", "1.2,0.3"):
            with self.assertRaisesRegex(ValueError, "읽지 못했습니다"):
                privacy.points_of([bad])


if __name__ == "__main__":
    unittest.main()
