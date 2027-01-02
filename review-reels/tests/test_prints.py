"""앨범을 찍은 사진·네컷 사진 (그려서 만든 그림으로만 시험한다)."""

import shutil
import unittest
from pathlib import Path

import cv2
import numpy as np

from . import material as mt
from reels import edit, plan_montage, prints
from reels.config import Canvas
from reels.folder import parse_info_text
from reels.media import prepare_media
from reels.prints import Sheet
from reels.subtitles import place_notes, write_ass
from reels.timeline import FPS

CV = Canvas()


def scene(seed: int, w: int, h: int) -> np.ndarray:
    """가장자리까지 색과 무늬가 있는 그림 (사진처럼)."""
    im = mt.picture(seed, w, h).astype(np.int16)
    im += np.random.default_rng(seed).normal(0, 9, im.shape).astype(np.int16)
    return np.clip(im * 0.8, 0, 255).astype(np.uint8)


def album(seed: int, corners: list[tuple[float, float]], size=(1600, 1200)) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """앨범 종이 위의 사진을 비스듬히 찍은 것. (찍은 사진, 네 모서리, 원래 사진)"""
    w, h = size
    photo = scene(seed, 1200, 900)
    quad = np.float32(corners)
    yy, xx = np.mgrid[0:h, 0:w]
    page = np.stack([205 + 14 * xx / w, 212 + 10 * yy / h, 214 + 8 * xx / w], axis=2)
    page = np.clip(page + np.random.default_rng(seed).normal(0, 1.5, page.shape), 0, 255).astype(np.uint8)
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [1200, 0], [1200, 900], [0, 900]]), quad)
    cv2.warpPerspective(photo, M, (w, h), dst=page, borderMode=cv2.BORDER_TRANSPARENT, flags=cv2.INTER_AREA)
    return page, quad, photo


def strip(rows: int, cols: int, gap: int = 14, seed: int = 0) -> tuple[np.ndarray, list[tuple[int, int, int, int]]]:
    """색종이 무늬 바탕의 네컷 사진."""
    w, h, m = 420, 300, 40
    W, H = 2 * m + cols * w + (cols - 1) * gap, 2 * m + rows * h + (rows - 1) * gap + 120
    im = np.full((H, W, 3), (232, 236, 250), np.uint8)
    rng = np.random.default_rng(seed)
    for _ in range(70):
        c = (int(rng.integers(0, W)), int(rng.integers(0, H)))
        cv2.circle(im, c, int(rng.integers(4, 12)), tuple(int(v) for v in rng.integers(90, 250, 3)), -1, cv2.LINE_AA)
    boxes = []
    for r in range(rows):
        for c in range(cols):
            x, y = m + c * (w + gap), m + r * (h + gap)
            im[y:y + h, x:x + w] = scene(seed * 100 + r * cols + c, w, h)
            boxes.append((x, y, x + w, y + h))
    return im, boxes


def save(name: str, im: np.ndarray) -> Path:
    out = mt.folder() / "prints" / name
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tobytes())
    return out


class Strips(unittest.TestCase):
    def test_every_panel_is_found_in_reading_order(self):
        for rows, cols in ((4, 1), (3, 1), (2, 2), (3, 2)):
            im, want = strip(rows, cols, seed=rows * 10 + cols)
            got = prints.panels(im)
            self.assertEqual(len(got), len(want), (rows, cols))
            self.assertLessEqual(np.abs(np.array(got) - np.array(want)).max(), 4, (rows, cols))

    def test_other_pictures_are_left_alone(self):
        for seed in range(6):
            self.assertEqual(prints.panels(scene(seed, 900, 1200)), [])
        self.assertEqual(prints.panels(strip(2, 1)[0]), [])                  # 두 장을 붙인 비교 사진은 네컷이 아니다


class Album(unittest.TestCase):
    TILTED = [(150, 90), (1470, 130), (1440, 1110), (120, 1060)]

    def test_page_is_removed_and_print_made_square(self):
        im, quad, photo = album(3, self.TILTED)
        got = prints.corners(im)
        self.assertIsNotNone(got)
        self.assertLess(np.abs(got - quad).max(), 0.012 * 1600)
        flat = prints.flatten(im, got)
        self.assertAlmostEqual(flat.shape[1] / flat.shape[0], 4 / 3, delta=0.05)
        a = cv2.resize(cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY), (120, 90), interpolation=cv2.INTER_AREA)
        b = cv2.resize(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY), (120, 90), interpolation=cv2.INTER_AREA)
        self.assertGreater(np.corrcoef(a.ravel(), b.ravel())[0, 1], 0.95)

    def test_ordinary_photos_are_left_alone(self):
        for seed in range(4):
            self.assertIsNone(prints.corners(scene(seed, 1200, 900)))
        door = scene(11, 1200, 900)                                          # 밝은 판자벽 사이로 보이는 문 안쪽
        planks = 178 + 14 * np.sin(np.arange(900) / 5.0)[:, None, None] + np.random.default_rng(2).normal(0, 9, (900, 330, 3))
        door[:, :330] = np.clip(planks, 0, 255)
        door[:, 880:] = np.clip(planks[:, :320], 0, 255)
        self.assertIsNone(prints.corners(door))
        white = np.full((900, 1200, 3), 246, np.uint8)
        white[250:650, 420:800] = scene(9, 380, 400)                         # 흰 배경에 놓인 상자
        self.assertIsNone(prints.corners(white))

    def test_two_sides_are_enough_only_next_to_other_album_photos(self):
        im = album(5, [(130, -60), (1720, -40), (1700, 1100), (90, 1080)])[0]
        self.assertIsNone(prints.corners(im))
        self.assertIsNotNone(prints.corners(im, near_album=True))

    def test_white_frame_is_trimmed_but_not_called_old(self):
        framed = np.full((1200, 1000, 3), 255, np.uint8)
        framed[60:1040, 60:940] = scene(12, 880, 980)
        s = prints.look(framed)
        self.assertIsNotNone(s.quad)
        self.assertTrue(s.framed)
        self.assertFalse(prints.look(album(3, self.TILTED)[0]).framed)
        self.assertEqual(prints.settle({0: s})[1], set())

    def test_nothing_outside_the_shot_is_invented(self):
        im = scene(4, 400, 300)
        flat = prints.flatten(im, np.float32([[0, 0], [400, 0], [440, 300], [0, 300]]))      # 오른쪽 아래가 찍히지 않음
        self.assertLess(flat.shape[1], 415)
        self.assertGreater(np.abs(np.diff(flat[:, -6:].astype(int), axis=1)).mean(), 1.0)    # 늘어난 줄무늬가 아니다

    def test_only_album_photos_are_turned(self):
        quad = np.zeros((4, 2), np.float32)
        lying = [0.0, 0.01, 0.0, 0.10]
        turn, old, maybe = prints.settle({
            0: Sheet((2000, 1500), quad=quad, facing=lying), 1: Sheet((2000, 1500), quad=quad, facing=lying),
            2: Sheet((2000, 1500), quad=quad, facing=[0.0, 0.06, 0.0, 0.08]),              # 애매하면 다른 앨범 사진을 따른다
            3: Sheet((2000, 1500), facing=lying),                                          # 여백 없이 꽉 차게 찍은 앨범 사진
            4: Sheet((3000, 4000), facing=lying),                                          # 누워 있는 아기를 찍은 보통 사진
            5: Sheet((2000, 1500), quad=quad, facing=[0.10, 0.0, 0.0, 0.0])})
        self.assertEqual(turn, {0: 3, 1: 3, 2: 3, 3: 3})
        self.assertEqual(old, {0, 1, 2, 3, 5})
        self.assertEqual(maybe, {4: 3})


class InReels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = [save("a_오늘.jpg", scene(21, 900, 1200)), save("b_네컷.jpg", strip(4, 1, seed=7)[0]),
                     save("c_앨범.jpg", album(8, Album.TILTED)[0]), save("d_오늘.jpg", scene(22, 1200, 900))]
        cls.media = prepare_media(cls.paths, mt.folder() / "prints_work", mt.quiet, paper=True)

    def plan(self, **k):
        return plan_montage.build(self.media, cv=CV, log=mt.quiet, **k)

    def test_panels_become_separate_clips(self):
        self.assertEqual([m.src.name for m in self.media],
                         ["a_오늘.jpg", *(f"b_네컷-{i}.jpg" for i in (1, 2, 3, 4)), "c_앨범.jpg", "d_오늘.jpg"])
        self.assertEqual([m.origin for m in self.media], [0, 1, 1, 1, 1, 2, 3])
        self.assertEqual([m.index for m in self.media], list(range(7)))
        self.assertEqual([m.paper for m in self.media], ["", *["strip"] * 4, "album", ""])

    def test_reviews_never_touch_the_photos(self):
        plain = prepare_media(self.paths, mt.folder() / "prints_off", mt.quiet)
        self.assertEqual([(m.src.name, m.paper) for m in plain], [(p.name, "") for p in self.paths])

    def test_unreadable_photo_does_not_shift_the_rest(self):
        bad = mt.folder() / "prints" / "broken.jpg"
        bad.write_bytes(b"not a photo")
        got = prepare_media([self.paths[1], bad, self.paths[3]], mt.folder() / "prints_bad", mt.quiet, paper=True)
        self.assertEqual([m.src.name for m in got], [*(f"b_네컷-{i}.jpg" for i in (1, 2, 3, 4)), "d_오늘.jpg"])
        self.assertTrue(all(m.path.exists() and m.path.name == f"m{m.index:02d}.jpg" for m in got))

    def test_old_photos_first_and_panels_flip_in_place(self):
        tl = self.plan()
        self.assertEqual(tl.problems(), [])
        self.assertEqual([s.media for s in tl.shots], [5, 0, 1, 2, 3, 4, 6])
        four = tl.shots[2:6]
        self.assertEqual(len({s.frame for s in four}), 1)
        self.assertEqual(len({s.focus for s in four}), 1)
        self.assertEqual([s.trans for s in four[1:]], ["cut"] * 3)
        self.assertTrue(all(0.5 * FPS <= s.frames <= 1.1 * FPS for s in four))

    def test_panels_flip_on_the_beat(self):
        three = [m for m in self.media if m.src.name != "b_네컷-4.jpg"]          # 자리 수로 나누어떨어지지 않는 칸 수
        keep = [m.index for m in three]
        for seconds in (20.0, 6.0):                                          # 음악이 영상보다 짧아도
            tl = self.plan(music=str(mt.beat_music(seconds)), order=keep)
            at = [s.t0 for s in tl.shots if self.media[s.media].paper == "strip"]
            self.assertEqual(len(at), 3)
            for t in at:                                                     # 120 BPM = 0.5초마다 한 박
                self.assertLess(abs(t / 0.5 - round(t / 0.5)) * 0.5, 0.06, (seconds, at))

    def test_plan_keeps_what_a_person_wrote(self):
        rows = [{"clip": "c_앨범.jpg", "length": 2, "text": "1988. 5. 5", "zoom": 1.2, "focus": [0.4, 0.5], "move": "left", "amount": 0.2},
                {"clip": "b_네컷.jpg", "length": 3.2, "text": "생일", "title": "그리고, 지금", "transition": "dissolve"},
                {"clip": "d_오늘.jpg", "length": 2, "frame": "fit:0.80"}, {"clip": "b_네컷-2.jpg", "length": 1, "move": "left", "frame": "fit:1"}]
        chosen = edit.montage_shots({"shots": rows}, self.media, mt.quiet)
        self.assertEqual([r["media"] for r in chosen], [5, 1, 2, 3, 4, 6, 2])                # 네컷은 파일 이름만 적어도 칸마다
        tl = self.plan(chosen=chosen, title="사진첩", style="natural")
        self.assertEqual((tl.shots[0].zoom, tl.shots[0].focus, tl.shots[0].move, tl.shots[0].amount), (1.2, (0.4, 0.5), "left", 0.2))
        self.assertEqual([s.frame for s in tl.shots[-2:]], ["fit:0.80", "fit:1"])
        self.assertEqual((tl.shots[-1].move, tl.shots[2].move), ("left", "in"))
        self.assertEqual([(b.kind, b.text) for b in tl.badges], [("note", "1988. 5. 5"), ("note", "생일"), ("title", "그리고, 지금")])
        self.assertAlmostEqual(tl.badges[1].end, tl.shots[4].t1, delta=0.1)  # 네컷을 넘기는 동안 계속
        self.assertLessEqual(tl.title_until, tl.shots[1].t0)                 # 첫 제목과 장 제목이 겹치지 않는다
        again = edit.montage_plan(tl, self.media, "natural", title="사진첩")["shots"]
        self.assertEqual({k: again[0][k] for k in ("text", "zoom", "focus", "move", "amount")}, {k: rows[0][k] for k in ("text", "zoom", "focus", "move", "amount")})
        self.assertEqual([r["title"] for r in again if "title" in r], ["그리고, 지금"])

    def test_notes_sit_under_the_photo_or_on_a_dark_plate(self):
        rows = [{"media": 0, "length": 2, "text": "꽉 찬 사진"}, {"media": 6, "length": 2, "text": "여백 있는 사진"}]
        tl = self.plan(chosen=rows, style="natural")
        place_notes(tl, [(0, 0, 1080, 1920), (0, 460, 1080, 810)], lambda t: np.zeros((24, 24), np.float32), "9:16", 1920)
        full, under = tl.badges
        self.assertTrue(full.plate)
        self.assertFalse(under.plate)
        self.assertGreater(under.y["9:16"], 460 + 810)
        out = mt.folder() / "note.ass"
        write_ass(out, tl, "9:16", "Pretendard", "없는글꼴.ttf")
        lines = [x for x in out.read_text(encoding="utf-8").splitlines() if x.startswith("Dialogue") and "사진" in x]
        self.assertEqual([x.split(",")[3] for x in lines], ["NotePlate", "Note"])

    def test_setting_can_be_turned_off(self):
        for text, want in (("앨범사진: 그대로", "off"), ("네컷 사진: 끄기", "off"), ("앨범사진: 펴기", "auto")):
            self.assertEqual(parse_info_text(text)[1], {"prints": want})

    @classmethod
    def tearDownClass(cls):
        for d in ("prints_work", "prints_off", "prints_bad"):
            shutil.rmtree(mt.folder() / d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
