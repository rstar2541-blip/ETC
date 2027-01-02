"""글·설정 다루기: 자막 끊기, 이름 바로잡기, 제목, info.txt, 대본."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from . import material  # noqa: F401  (reels 를 찾을 수 있게)
from reels.config import DEFAULT_MODEL, Options, ReviewInfo
from reels.finish import spoken_captions
from reels.folder import parse_info_text
from reels.fonts import find_font
from reels.phrase import Tok, break_strength, group
from reels.script import Script, parse_manual, template_script, tidy_tags
from reels.speech import Word, respell
from reels.story import headline, topic
from reels.studio import title_from
from reels.subtitles import build_captions
from reels.timeline import Timeline

ROOT = Path(__file__).resolve().parent.parent


def fix(text: str, *names: str) -> str:
    words = [Word(w, i, i + 0.9) for i, w in enumerate(text.split())]
    respell(words, list(names))
    return " ".join(w.text for w in words)


class Names(unittest.TestCase):
    def test_same_sound_is_respelled(self):
        self.assertEqual(fix("그렇게 시눙상회에 들어가게 됐어", "신웅상회"), "그렇게 신웅상회에 들어가게 됐어")
        self.assertEqual(fix("시눙 상회에서 일했지", "신웅상회"), "신웅상회에서 일했지")
        self.assertEqual(fix("이지니 생메르 버터", "이즈니 생메르"), "이즈니 생메르 버터")

    def test_other_words_are_left_alone(self):
        for t in ("시늉만 하는 사람", "소리가 안 나 답답해요", "박서훈 과장님", "신웅상회는 좋은 가게"):
            self.assertEqual(fix(t, "신웅상회", "안나", "박서연"), t)

    def test_two_listed_names_do_not_swallow_each_other(self):
        self.assertEqual(fix("박서현 씨와 박서연 씨", "박서연", "박서현"), "박서현 씨와 박서연 씨")

    def test_times_stay_in_order(self):
        words = [Word("이즈니생메르가", 1.0, 2.0), Word("최고", 2.1, 2.5)]
        respell(words, ["이즈니 생메르"])
        self.assertEqual([w.text for w in words], ["이즈니", "생메르가", "최고"])
        self.assertAlmostEqual(words[0].start, 1.0)
        self.assertAlmostEqual(words[1].end, 2.0)


class Captions(unittest.TestCase):
    def test_fits_my_style(self):
        """CLAUDE.md 스타일: 한 화면 최대 4단어·12자."""
        text = "1909년부터 이어 온 노르망디 버터라서 그런지 풍미가 정말 깊고 진하더라고요 빵에 그대로 올려 드셔 보세요"
        toks = [Tok(w, i * 0.35, i * 0.35 + 0.3) for i, w in enumerate(text.split())]
        parts = group(toks)
        self.assertEqual([t.text for p in parts for t in p], text.split())
        for p in parts:
            self.assertLessEqual(len(p), 4)
            self.assertLessEqual(len("".join(t.text for t in p)), 13)

    def test_words_that_belong_together(self):
        def split(text: str) -> list[str]:
            return [" ".join(t.text for t in p) for p in group([Tok(w, i * 0.4, i * 0.4 + 0.36) for i, w in enumerate(text.split())])]

        self.assertEqual(split("우리 아기는 거부감 없이 잘 받아먹더라고요."), ["우리 아기는 거부감 없이", "잘 받아먹더라고요."])
        self.assertEqual(split("아기한테 주기 마음이 놓이더라고요."), ["아기한테 주기", "마음이 놓이더라고요."])
        self.assertEqual(split("나는 1990년 10월 12일 서울에서 태어났어."), ["나는", "1990년 10월 12일", "서울에서 태어났어."])

    def test_permission_is_not_split(self):
        """"들어가도 / 되는지" 처럼 허락을 묻는 말이 갈라지지 않는다."""
        for text in ("지금 들어가도 되는지 물어보는 것", "이제 먹어도 돼요 천천히", "지금 가도 괜찮아요 정말"):
            w = text.split()
            i = next(k for k, x in enumerate(w) if x.endswith("도"))
            self.assertLess(break_strength(w)[i], 0.15, text)

    def test_subtitle_file_has_every_word_once(self):
        """같은 순간에 시작하는 두 낱말("이 집")이 자막 파일에서 하나로 바뀌지 않는다. 마침표·쉼표는 되살린다."""
        words = [("이", 0.5, 0.5), ("집", 0.5, 0.9), ("고양이가,", 0.9, 1.5), ("아침을", 1.6, 2.1), ("엽니다.", 2.1, 2.9)]
        tl = Timeline("montage", 120, words=words)
        tl.captions = build_captions([Tok(*w) for w in words], "9:16", str(find_font(lambda *_: None).file), [], 4.0)
        self.assertNotIn(",", tl.captions[0].text)
        self.assertEqual(" ".join(c.text for c in spoken_captions(tl)), "이 집 고양이가, 아침을 엽니다.")

    def test_name_is_not_split(self):
        toks = [Tok(w, i * 0.3, i * 0.3 + 0.28) for i, w in enumerate("오늘은 갤럭시 북6 를 직접 써 봤어요".split())]
        self.assertTrue(any("갤럭시 북6" in " ".join(t.text for t in p) for p in group(toks, names=["갤럭시 북6"])))


class Titles(unittest.TestCase):
    def test_folder_names(self):
        self.assertEqual(title_from("01_제주도-여행"), "제주도 여행")
        for n in ("IMG_0123", "100APPLE", "새 폴더 (2)", "영상 편집 2", "test_a"):
            self.assertEqual(title_from(n), "")

    def test_topic_comes_from_speech(self):
        said = ["안녕하세요.", "오늘은 제가 요즘 매일 쓰는 텀블러를 소개할게요.", "가벼워서 좋아요."]
        self.assertEqual(topic(said), "요즘 매일 쓰는 텀블러")
        self.assertEqual(headline(said), "요즘 매일 쓰는 텀블러")


class Settings(unittest.TestCase):
    def test_form_has_no_unknown_lines(self):
        info, opts, warnings = parse_info_text((ROOT.parent / "reels-inbox/_양식/info.txt").read_text(encoding="utf-8"))
        self.assertEqual(warnings, [])
        o = Options.from_dict(opts)
        self.assertEqual((o.mode, o.pace, o.quality, o.aspect, o.subtitle_style), ("auto", "natural", "final", "9:16", "highlight"))
        self.assertEqual(o.wan, "auto")
        self.assertEqual(ReviewInfo.from_dict(info).rating, 4.5)

    def test_non_review_keys(self):
        _, opts, warnings = parse_info_text("편집방식: 말하는 영상\n말사이쉼: 빠르게\n군말: 남기기\n나오는 이름: 김하나, 진주상회\n현장소리: 끄기\n회전: 1:90, 2:270\n사진움직임: 아니오")
        self.assertEqual(warnings, [])
        o = Options.from_dict(opts)
        self.assertEqual((o.mode, o.pace, o.fillers, o.sound, o.wan), ("talk", "fast", False, "off", "off"))
        self.assertEqual(o.terms(), ["김하나", "진주상회"])
        self.assertEqual(o.turns(3), {0: 1, 1: 3})

    def test_messages_survive_korean_windows(self):
        """윈도우에서 다른 프로그램이 기록을 받을 때(cp949)도 ✅ 에서 멈추지 않고 한글이 읽힌다."""
        r = subprocess.run([sys.executable, "-c", "import reels; print('✅ 완료')"], cwd=ROOT, capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp949"})
        self.assertEqual((r.returncode, r.stdout.decode("utf-8").strip()), (0, "✅ 완료"))

    def test_options_survive_a_round_trip(self):
        o = Options.from_dict({"mode": "montage", "look": "warm", "fit_seconds": "30", "show_title": False, "words": "가나, 다라"})
        self.assertEqual(Options.from_dict(o.to_dict()), o)
        self.assertEqual(o.model, DEFAULT_MODEL)


class Scripts(unittest.TestCase):
    def test_manual_script(self):
        sc = parse_manual("# 치즈 돈까스 후기\n[1] 먹어봤습니다!\n[2,3] 치즈가 늘어나요 | 쭉쭉\n저장하세요!", ReviewInfo(name="돈까스"), 3)
        self.assertEqual(sc.title, "치즈 돈까스 후기")
        self.assertEqual([s.media for s in sc.scenes[:2]], [[0], [1, 2]])
        self.assertEqual(sc.scenes[1].emphasis, "쭉쭉")

    def test_round_trip_and_bad_media_numbers(self):
        d = {"title": "제목", "scenes": [{"narration": "안녕", "media": [0, 9], "hints": [{"media": 0, "near": 1.5}]}], "hashtags": ["#a"]}
        sc = Script.from_dict(d, 2)
        self.assertTrue(all(0 <= k < 2 for s in sc.scenes for k in s.media))
        self.assertEqual(Script.from_dict(sc.to_dict(), 2).to_dict(), sc.to_dict())

    def test_hashtags_are_tidied(self):
        self.assertEqual(tidy_tags(["육아", "#일상", "# 새해 인사", "육아", " ", "#"]), ["#육아", "#일상", "#새해인사"])
        self.assertEqual(tidy_tags(None), [])

    def test_sponsored_review_is_marked(self):
        sc = template_script(ReviewInfo(name="버터", pros=["부드러워요"], sponsored=True), 2)
        self.assertIn("#광고", sc.hashtags)
        self.assertTrue(sc.post_caption.startswith("[광고]"))


if __name__ == "__main__":
    unittest.main()
