"""말하는 영상의 편집 두뇌: 들은 결과(문장·쉼·군말) → 컷편집 타임라인.

편집자가 하는 판단을 규칙으로 옮겼다.
- 긴 쉼·군말·다시 말한 부분을 덜어내되, 문장 사이에는 숨 쉴 만큼 남긴다 (다닥다닥 붙이지 않는다).
- 소리는 가장 조용한 순간에 자르고 0.02초 겹쳐 '틱' 소리가 나지 않게 한다.
- 화면이 튀는 자리는 셋 중 하나로 가린다: 거의 안 변했으면 그대로, 조금 변했으면 움직임을 이어 붙이고(모프),
  많이 변했으면 화면 크기를 바꿔 '다른 컷'처럼 보이게 한다.
- 같은 사람을 찍은 컷끼리는 얼굴 자리가 똑같아야 한다. 컷마다 따로 맞추면 화면이 움찔거린다.
- 말이 없는 영상·사진이 함께 있으면 설명 화면(B롤)으로 튀는 자리를 덮는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import ff
from .audio import SR, decode
from .camera import best_center, crop_need
from .config import Canvas
from .media import Media
from .narration import TURN
from .plan_review import Footage, _photo_move, _video_move, exposure_match
from .speech import HOP, Listening, Sentence, Word, runs_of
from .timeline import FPS, Shot, Timeline

LEAD = 0.12               # 첫 말 앞
TAIL = 0.45               # 마지막 말 뒤
PACE = {"calm": 1.5, "natural": 1.0, "fast": 0.6, "none": 100.0}   # 말 사이 쉼의 배율 (none = 쉼은 그대로 두고 군말만)
MORPH = 6                 # 모프 전환 길이(프레임)
XFADE = 0.02              # 소리 이음매 겹침(초)


@dataclass
class Piece:
    """원본에서 그대로 이어 쓰는 한 토막."""
    media: int
    a: float
    b: float
    sentence: int                          # 이 토막이 시작되는 문장 번호
    words: list[Word] = field(default_factory=list)
    start: int = 0                         # 타임라인 프레임
    frames: int = 0
    first: bool = False                    # 문장의 첫 토막

    @property
    def t0(self) -> float:
        return self.start / FPS


# ---------------------------------------------------------------- 1. 무엇을 남길까

def _pause(prev: Word, nxt: Word, new_sentence: bool, pace: float, limit: float | None) -> float:
    """두 말 사이에 남길 쉼(초)."""
    if new_sentence:
        base = 0.46 if TURN.match(nxt.text) else 0.36 if re.search(r"[?!]$", prev.text) else 0.30
    elif re.search(r"[,:;]$", prev.text) or re.search(r"(고|며|면|서|는데|은데|지만|니까)[,.]?$", prev.text):
        base = 0.20
    else:
        base = 0.14
    g = base * pace
    return min(g, limit) if limit else g


def _snap(p: float, q: float, b0: float, a1: float, cuts: list[float], v: np.ndarray) -> tuple[float, float]:
    """쉼에서 덜어낼 구간 [p, q] 를, 원본 화면이 바뀌는 순간과 맞춘다 (b0 = 앞말 끝, a1 = 뒷말 시작).

    맞추지 않으면 앞말 뒤에 다음 장면이 잠깐 비치거나, 뒷말 앞에 이전 장면이 잠깐 남는다."""
    quiet = lambda a, b: b <= a or not v[int(a / HOP): int(b / HOP) + 1].any()  # noqa: E731
    after = [c for c in cuts if b0 - 0.01 < c < p]
    if after:                                              # 앞말 뒤 여백에 다음 장면이 들어온다
        c = max(after[0], b0 + 0.01)
        d = p - c
        return (c, q - d) if q - d > c + 0.05 and quiet(q - d, q) else (c, max(q, c))
    before = [c for c in cuts if q < c < a1 + 0.01]
    if before:                                             # 뒷말 앞 여백에 이전 장면이 남아 있다
        c = min(before[-1], a1 - 0.01)
        d = c - q
        return (p + d, c) if p + d < c - 0.05 and quiet(p, p + d) else (min(p, c), c)
    return p, q


def cut_pieces(order: list[Sentence], heard: dict[int, Listening], pace: float = 1.0, limit: float | None = None,
               lead: float = LEAD, tail: float = TAIL, scenes: dict[int, list[float]] | None = None) -> list[Piece]:
    """남길 문장들(순서대로) → 원본 토막들. limit = 쉼을 이보다 길게 두지 않는다 (사용자가 정한 값).

    scenes = 소재마다 원본 화면이 바뀌는 시각들 (컷을 그 자리에 맞춘다)."""
    # 같은 영상에서 순서대로 이어지는 문장은 한 덩어리로 처리한다
    groups: list[list[tuple[int, Sentence]]] = []
    for n, s in enumerate(order):
        if not s.kept:
            continue
        last = groups[-1][-1][1] if groups else None
        if last is not None and last.media == s.media and s.start >= last.end - 0.05:
            groups[-1].append((n, s))
        else:
            groups.append([(n, s)])
    out: list[Piece] = []
    for g in groups:
        li = heard[g[0][1].media]
        cuts = (scenes or {}).get(li.media, [])
        words = [(n, w) for n, s in g for w in s.kept]
        chosen = {id(w) for _, w in words}
        lost = [w for s in li.sentences for w in s.words if id(w) not in chosen]   # 군말·다시 말한 것·뺀 문장
        lo, hi = max(0.0, words[0][1].start - lead), min(li.duration, words[-1][1].end + tail)
        # 앞뒤 여백에 남의 말(뺀 문장)이 들어오지 않게
        v = li.voiced
        i = int(words[0][1].start / HOP) - 1
        while i > lo / HOP and not v[min(i, len(v) - 1)]:
            i -= 1
        lo = max(lo, (i + 1) * HOP) if i > lo / HOP else lo
        i = int(words[-1][1].end / HOP) + 1
        while i < hi / HOP and i < len(v) and not v[i]:
            i += 1
        hi = min(hi, i * HOP + 0.01) if i < hi / HOP else hi
        first, last = words[0][1].start, words[-1][1].end  # 여백에 다른 장면이 비치지 않게
        lo = max([lo, *(c for c in cuts if lo < c < first - 0.02)])
        hi = min([hi, *(c for c in cuts if last + 0.15 < c < hi)])
        # 남길 소리 표시
        n = len(v)
        want = np.zeros(n, bool)
        mine = np.zeros(n, bool)
        for _, w in words:
            mine[int(w.start / HOP): int(np.ceil(w.end / HOP))] = True
        gone = np.zeros(n, bool)
        for w in lost:
            gone[int(w.start / HOP): int(np.ceil(w.end / HOP))] = True
        for a, b in runs_of(v & ~(gone & ~mine), True):
            has = mine[a:b].any()
            inside = lo <= a * HOP and b * HOP <= hi
            if has or (inside and (b - a) * HOP >= 0.7 and not _faint(li, a, b)):   # 웃음처럼 긴 소리는 남긴다
                want[a:b] = True
        want |= mine
        keep = [(a * HOP, b * HOP) for a, b in runs_of(want, True) if b * HOP > lo and a * HOP < hi]
        # 단어가 없는 아주 짧은 조각은 버린다
        keep = [(a, b) for a, b in keep if b - a > 0.05 or mine[int(a / HOP): int(b / HOP) + 1].any()]
        if not keep:
            continue
        sent_at = [(w.start, n) for n, w in words]
        parts, cur = [], lo
        for (a0, b0), (a1, b1) in zip(keep, keep[1:]):
            before = [w for _, w in words if w.start < b0 + 0.01]
            after = [(n, w) for n, w in words if w.end > a1 - 0.01 and w.start >= a1 - 0.05]
            pw, (nn, nw) = (before[-1] if before else words[0][1]), (after[0] if after else words[-1])
            pn = max([n for t, n in sent_at if t < b0 + 0.01], default=words[0][0])
            g_want = _pause(pw, nw, nn != pn, pace, limit)
            real = a1 - b0
            i0, i1 = int(b0 / HOP), int(a1 / HOP)
            noisy = v[i0:i1]
            if not noisy.any() and real <= g_want + 0.13:
                continue                                   # 자연스러운 쉼은 그대로 둔다
            head = float(np.argmax(noisy)) * HOP if noisy.any() else real        # 말 뒤의 조용한 길이
            foot = float(np.argmax(noisy[::-1])) * HOP if noisy.any() else real  # 말 앞의 조용한 길이
            p = b0 + min(max(0.0, head - 0.01), 0.6 * g_want)
            q = a1 - min(max(0.0, foot - 0.01), 0.4 * g_want)
            if q - p < 0.10:
                continue
            p, q = _snap(p, q, b0, a1, cuts, v)
            parts.append((cur, p))
            cur = q
        parts.append((cur, hi))
        for a, b in parts:
            ws = [(n, w) for n, w in words if a - 0.02 <= (w.start + w.end) / 2 < b + 0.02]
            pn = max([n for t, n in sent_at if t < b], default=words[0][0]) if not ws else ws[0][0]
            f = max(5, int(round((b - a) * FPS)))
            out.append(Piece(li.media, a, a + f / FPS, pn, [w for _, w in ws], 0, f))
    at, seen = 0, set()
    for p in out:
        p.start, at = at, at + p.frames
        p.first = p.sentence not in seen
        seen.add(p.sentence)
    return out


def _faint(li: Listening, a: int, b: int) -> bool:
    """말소리보다 훨씬 작은 소리 (멀리서 난 소리·숨소리)."""
    level = float(np.percentile(li.db[li.voiced], 60)) if li.voiced.any() else -20.0
    return float(np.percentile(li.db[a:b], 80)) < level - 16


def splice(pieces: list[Piece], heard: dict[int, Listening], total: int) -> np.ndarray:
    """토막들을 이어 한 줄의 소리로. 이음매는 살짝 겹치고 길이는 프레임 수와 정확히 같다."""
    x = {k: decode(heard[k].track, SR, 1) for k in {p.media for p in pieces}}
    f = int(XFADE * SR / 2)
    out = np.zeros(int(round(total / FPS * SR)) + f, np.float32)
    up = np.sin(np.linspace(0, np.pi / 2, 2 * f, dtype=np.float32))
    for i, p in enumerate(pieces):
        src = x[p.media]
        a, n = int(round(p.a * SR)), int(round(p.frames / FPS * SR))
        at = int(round(p.start / FPS * SR))
        i0, i1 = a - f, a + n + f                          # 양쪽으로 조금 더 읽어 겹친다
        seg = src[max(0, i0): max(0, min(len(src), i1))]
        seg = np.pad(seg, (max(0, -i0), max(0, i1 - max(i0, len(src))) if i1 > len(src) else 0))[: 2 * f + n].copy()
        if len(seg) < 2 * f + n:
            seg = np.pad(seg, (0, 2 * f + n - len(seg)))
        seg[: 2 * f] *= up
        seg[-2 * f:] *= up[::-1]
        s0 = at - f
        cut = max(0, -s0)
        k = min(len(seg) - cut, len(out) - (s0 + cut))
        out[s0 + cut: s0 + cut + k] += seg[cut: cut + k]
    return out[: int(round(total / FPS * SR))]


def spoken_words(pieces: list[Piece]) -> tuple[list[tuple[str, float, float]], list[int]]:
    """타임라인 시각의 단어들과, 새 자막으로 시작할 자리(문장이 바뀌는 곳)."""
    words, breaks, last = [], [], None
    for p in pieces:
        for w in p.words:
            if not w.text:
                continue
            s = p.t0 + min(max(0.0, w.start - p.a), p.frames / FPS)
            e = p.t0 + min(max(0.0, w.end - p.a), p.frames / FPS)
            if p.sentence != last:
                breaks.append(len(words))
                last = p.sentence
            words.append((w.text, float(s), float(max(e, s + 0.04))))
    return words, breaks


# ---------------------------------------------------------------- 2. 어떻게 보여 줄까

def _look(m: Media, t: float, size: tuple[int, int]) -> np.ndarray | None:
    with ff.FrameReader(m.path, m.info, *size, max(0.0, t), 0.4, gray=True, threads=1, flags="area") as rd:
        return rd.read()


def seam(m: Media, end: float, start: float) -> tuple[str, float, float]:
    """이음매 앞뒤 화면을 비교한다. (종류, 화면 차이, 배경이 움직인 정도: 화면 폭 비율).

    종류: same = 거의 같음 · morph = 움직임으로 이을 수 있음 · jump = 확 튐."""
    from .vision import analysis_size

    size = analysis_size(m.width, m.height, 320)
    a, b = _look(m, end - 0.5 / FPS, size), _look(m, start, size)
    if a is None or b is None:
        return "jump", 99.0, 1.0
    a, b = cv2.GaussianBlur(a, (0, 0), 1.0), cv2.GaussianBlur(b, (0, 0), 1.0)
    d = float(cv2.absdiff(a, b).mean())
    if d < 1.6:
        return "same", d, 0.0
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    f, g = dis.calc(a, b, None), dis.calc(b, a, None)
    h, w = a.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    back = cv2.remap(g, xx + f[..., 0], yy + f[..., 1], cv2.INTER_LINEAR)
    mag = np.linalg.norm(f, axis=2)
    good = np.linalg.norm(f + back, axis=2) <= 1.0 + 0.1 * mag
    bad = 1.0 - float(good.mean())
    shift = float(np.median(mag[good])) / w if good.mean() > 0.3 else 1.0
    warped = cv2.remap(b, xx + f[..., 0], yy + f[..., 1], cv2.INTER_LINEAR)
    left = float(cv2.absdiff(a, warped).mean())
    if bad < 0.12 and left < 4.5 and float(np.percentile(mag, 97)) < 0.075 * w:
        return "morph", d, shift
    return "jump", d, shift


def face_of(m: Media, spans: list[tuple[float, float]]) -> dict | None:
    """토막들에서 주인공 얼굴의 자리(가운데값)와 흔들리는 폭."""
    if m.scan is None:
        return None
    got, n = [], 0
    for a, b in spans:
        for fs in m.scan.faces[m.scan.sidx(a, b)]:
            n += 1
            if fs:
                x, y, w, h = max(fs, key=lambda q: q[2] * q[3])
                got.append((x + w / 2, y + h / 2, w, h))
    if n == 0 or len(got) < max(2, 0.45 * n):
        return None
    f = np.array(got)
    mid = np.median(f, axis=0)
    lo, hi = np.percentile(f, 10, axis=0), np.percentile(f, 90, axis=0)
    return {"x": float(mid[0]), "y": float(mid[1]), "w": float(mid[2]), "h": float(mid[3]),
            "dx": float(hi[0] - lo[0]), "dy": float(hi[1] - lo[1])}


def _focus(m: Media, face: dict, cv: Canvas) -> tuple[float, float]:
    """얼굴이 화면에서 눈높이(위에서 40% 안팎)에 오도록 보여 줄 점을 정한다."""
    r = m.aspect / cv.aspect
    shown = 1.0 if r >= 1 else r                           # 세로로 보이는 비율
    size = face["h"] / shown
    want = 0.45 if size > 0.30 else 0.40
    return face["x"], face["y"] + (0.45 - want) * shown


def same_frame(m: Media, spans: list[tuple[float, float]], cv: Canvas, face) -> str:
    """이 영상을 어떤 틀로 보여 줄지. 토막마다 크기가 달라지지 않게 영상 전체에서 한 번만 정한다."""
    shown = min(m.aspect / cv.aspect, cv.aspect / m.aspect)
    needs = []
    for a, b in spans:
        fs = m.faces_over(a, b) if face else []
        needs += [crop_need(m, m.map_over(a, b), fs, cv)] * max(1, int((b - a) * 4))
    need = float(np.percentile(needs, 80))
    return "fill" if need <= shown * 1.22 else f"fit:{need:.2f}"


def _still_focus(m: Media, spans: list[tuple[float, float]], cv: Canvas) -> tuple[float, float]:
    """얼굴이 없고 카메라가 멈춰 있는 영상: 모든 토막을 합쳐 가장 잘 담기는 자리 하나."""
    imp = np.mean([m.map_over(a, b) for a, b in spans], axis=0)
    r = m.aspect / cv.aspect
    hx, hy = (0.5 / r, 0.5) if r > 1 else (0.5, 0.5 * r)
    return best_center(imp.sum(axis=0), hx), best_center(imp.sum(axis=1), hy) - 0.05 * 2 * hy


def _by_scene(pieces: list[Piece], media: list[Media]) -> tuple[list[Piece], list[tuple[int, int]]]:
    """원본 안에서 화면이 바뀌는 곳마다 토막을 나눈다 (이미 편집된 영상·여러 장면을 이어 찍은 영상).

    (나눈 토막들, 토막마다 (소재, 원본 장면 번호))"""
    out, keys = [], []
    for p in pieces:
        m = media[p.media]
        # 0.35초보다 짧게 비치는 장면은 나누지 않는다 → 카메라가 앞(뒤) 장면의 마지막 그림을 붙잡아 준다
        cuts = [c for c in m.cuts if p.a + 0.35 < c < p.b - 0.35]
        at, frame = p.a, p.start
        for c in [*cuts, None]:
            f = p.start + p.frames - frame if c is None else int(np.ceil((c - p.a) * FPS - 0.05)) + p.start - frame
            if f < 8 and c is not None:
                continue
            q = Piece(p.media, at, at + f / FPS, p.sentence, [], frame, f, p.first and at == p.a)
            out.append(q)
            mid = (q.a + q.b) / 2
            keys.append((p.media, sum(1 for x in m.cuts if x <= mid)))
            at, frame = q.b, frame + f
    return out, keys


def _text_frame(m: Media, cv: Canvas) -> str | None:
    """화면에 박힌 글자가 잘리지 않는 틀. 글자가 없거나 꽉 채워도 다 보이면 None."""
    b = m.burned if m.kind == "video" and m.aspect > cv.aspect * 1.13 else None
    if b is None:
        return None
    wide = 2 * max(abs(b.left - 0.5), abs(b.right - 0.5)) + 0.04
    return None if wide <= cv.aspect / m.aspect else "fit" if wide > 0.85 else f"fit:{wide:.2f}"


def lay_shots(pieces: list[Piece], media: list[Media], cv: Canvas, frame: str = "auto", smooth: bool = True) -> tuple[list[Shot], dict]:
    """토막마다 컷 하나. 튀는 자리를 가리는 방법까지 정한다."""
    note = {"same": 0, "morph": 0, "punch": 0}
    pieces, keys = _by_scene(pieces, media)
    spans: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for p, k in zip(pieces, keys):
        spans.setdefault(k, []).append((p.a, p.b))
    faces = {k: face_of(media[k[0]], v) for k, v in spans.items()}
    text = {k: _text_frame(media[k], cv) for k in {p.media for p in pieces}} if frame == "auto" else {}
    frames = {k: (text.get(k[0]) or same_frame(media[k[0]], v, cv, faces[k])) if frame == "auto" else frame for k, v in spans.items()}
    shots: list[Shot] = []
    for p, k in zip(pieces, keys):
        m, f = media[p.media], faces[k]
        s = Shot(p.media, p.start, p.frames, p.a, 1.0, frame=frames[k], scene=p.sentence, sync=True, why="이어지는 말")
        if f is not None:
            r = m.aspect / cv.aspect
            half = 0.5 / r if r > 1 else 0.5
            if f["dx"] < 0.7 * half:                       # 자리를 옮기지 않으면 늘 같은 자리에 고정
                s.focus = _focus(m, f, cv)
        shots.append(s)
    if len(shots) < 2:
        _slow_push(shots, media, set())
        return shots, note

    pairs = [i for i in range(1, len(shots)) if keys[i] == keys[i - 1] and media[pieces[i].media].kind == "video"]
    kinds = dict(zip(pairs, ff.parallel(lambda i: seam(media[pieces[i].media], pieces[i - 1].b, pieces[i].a), pairs, workers=4)))
    for k, sp in spans.items():                            # 삼각대로 찍은 물건·화면 설명도 자리를 고정한다
        mine = [i for i in pairs if keys[i] == k]
        if faces[k] is None and mine and max(kinds[i][2] for i in mine) < 0.012 and frames[k] == "fill":
            f = _still_focus(media[k[0]], sp, cv)
            for s, q in zip(shots, keys):
                if q == k:
                    s.focus = f

    def punch_of(k: tuple[int, int]) -> float:
        f, m = faces[k], media[k[0]]
        sharp = min(m.width / cv.full.w, m.height / cv.full.h)
        top = 1.12 if sharp < 0.6 else 1.18
        if f is None:
            return min(top, 1.12)
        size = f["h"] / (1.0 if m.aspect >= cv.aspect else m.aspect / cv.aspect)
        return min(top, 1.10 if size > 0.42 else 1.14 if size > 0.2 else 1.18)

    zoomed, since = False, 0.0                             # 지금 다가간 상태인지, 마지막으로 크기를 바꾼 뒤 지난 시간
    hard: set[int] = set()
    for i in range(1, len(shots)):
        s, before = shots[i], shots[i - 1]
        since += before.frames / FPS
        if i not in kinds:                                 # 다른 영상으로 넘어가거나 원본에서도 화면이 바뀌는 곳
            zoomed, since = False, 0.0
            hard.add(i)
            continue
        kind = kinds[i][0]
        s.link = True
        z = punch_of(keys[i]) if not frames[keys[i]].startswith("fit") or not text.get(s.media) else 1.06
        long_enough = before.frames >= 14 and s.frames >= 14
        if kind == "same" and not (pieces[i].first and since > 7.0):
            note["same"] += 1
        elif kind == "morph" and smooth and long_enough and not (pieces[i].first and since > 6.0):
            s.trans, s.trans_frames = "morph", min(MORPH, before.frames // 3, s.frames // 3)
            s.why = "움직임을 이어 붙임"
            note["morph"] += 1
        elif since >= 1.7 or (pieces[i].first and since >= 1.1):
            zoomed, since = not zoomed, 0.0
            s.why = "화면 크기를 바꿔 이음"
            note["punch"] += 1
            hard.add(i)
        s.zoom = z if zoomed else 1.0
    _slow_push(shots, media, hard)
    return shots, note


def _strip(m: Media, t: float) -> np.ndarray:
    """박혀 있는 자막 자리만 잘라 낸 작은 그림 (같은 자막인지 견주는 데 쓴다)."""
    b = m.burned
    fr = _look(m, t, (480, max(2, int(round(480 / m.aspect)))))
    if fr is None:
        return np.zeros((16, 160), np.float32)
    h = fr.shape[0]
    return cv2.resize(fr[int(b.top * h): max(int(b.top * h) + 4, int(b.bottom * h) + 1)], (160, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


def _black(m: Media, t: float) -> bool:
    """t초 화면이 (박혀 있는 자막 말고는) 완전히 검은지. 밤 장면·불꽃놀이는 검은 화면이 아니다."""
    fr = _look(m, t, (160, max(2, int(round(160 / m.aspect)))))
    if fr is None:
        return False
    if m.burned is not None:
        h = fr.shape[0]
        fr = np.delete(fr, slice(max(0, int((m.burned.top - 0.03) * h)), int((m.burned.bottom + 0.03) * h) + 1), axis=0)
    return fr.size > 0 and float(np.percentile(fr, 99)) < 26


def fill_black(shots: list[Shot], media: list[Media]) -> tuple[list[Shot], float]:
    """원본 편집에서 끼어든 짧은 검은 화면을 이웃 장면으로 메운다. 말소리는 그대로 두고 이웃 장면을 조금 느리게 늘린다.

    사람이 말하는 얼굴은 늘리면 입이 어긋나므로, 이미 편집된 영상(박힌 자막이 있음)이거나 얼굴이 없는 장면만 늘린다."""
    out = list(shots)
    gone, slowest = 0.0, 0.5

    def stretch(s: Shot, frames: int) -> None:
        s.speed *= s.frames / (s.frames + frames)
        s.frames += frames
        s.why = "검은 화면을 메우려고 조금 느리게"

    def can(s: Shot | None, d: Shot) -> bool:
        if s is None or s.media != d.media or s.speed * s.frames / (s.frames + d.frames) < slowest:
            return False
        m, a, b = media[s.media], s.src_in, s.src_in + s.src_len
        dim = m.scan.luma[m.scan.idx(a, b)] < 26
        return dim.mean() < 0.5 and (m.burned is not None or m.scan.face_ratio(a, b) < 0.3)

    i = 0
    while i < len(out):
        d = out[i]
        m = media[d.media]
        if m.kind != "video" or m.scan is None:
            i += 1
            continue
        luma, t = m.scan.luma, m.scan.t
        sl = m.scan.idx(d.src_in, d.src_in + d.src_len)
        dim = luma[sl] < 26
        if len(out) > 1 and d.frames <= 1.6 * FPS and dim.mean() >= 0.6 and _black(m, d.src_in + d.src_len / 2):
            before, after = out[i - 1] if i else None, out[i + 1] if i + 1 < len(out) else None
            sides = [s for s in (before, after) if can(s, d)]
            if len(sides) == 2:
                if m.burned is not None:                   # 자막이 같은 쪽으로
                    me = _strip(m, d.src_in + d.src_len / 2)
                    alike = lambda t: float(np.abs(me - _strip(m, t)).mean())  # noqa: E731
                    sides.sort(key=lambda s: alike(s.src_in + s.src_len - 0.12 if s is before else s.src_in + 0.12))
                else:                                      # 덜 느려지는 쪽으로
                    sides.sort(key=lambda s: -s.frames)
            if sides:
                s = sides[0]
                if s is after:
                    s.start = d.start
                stretch(s, d.frames)
                gone += d.frames / FPS
                out.pop(i)
                continue
        elif dim.any() and not dim.all():                  # 컷의 처음이나 끝에 걸친 검은 화면
            ts = t[sl]
            head = float(ts[int(np.argmax(~dim))] - d.src_in) if dim[0] else 0.0
            tail = float(d.src_in + d.src_len - ts[len(dim) - int(np.argmax(~dim[::-1])) - 1]) if dim[-1] else 0.0
            head = head if 0 < head <= 0.6 and _black(m, d.src_in + min(0.04, head / 2)) else 0.0
            tail = tail if 0 < tail <= 0.6 and _black(m, d.src_in + d.src_len - min(0.04, tail / 2)) else 0.0
            keep = 1 - (head + tail) / d.src_len
            if head + tail > 0 and keep >= 0.6 and (m.burned is not None or m.scan.face_ratio(d.src_in, d.src_in + d.src_len) < 0.3):
                d.src_in += head
                d.speed *= keep
                d.why = "검은 화면을 메우려고 조금 느리게"
                gone += head + tail
        i += 1
    return out, gone


def _slow_push(shots: list[Shot], media: list[Media], hard: set[int]) -> None:
    """앞뒤가 이어지지 않는 긴 컷에만 아주 천천히 다가간다. 이어지는 컷에 넣으면 이음매에서 크기가 튄다."""
    for i, s in enumerate(shots):
        alone = (i == 0 or i in hard) and (i + 1 == len(shots) or i + 1 in hard)
        if alone and s.frames >= 3.2 * FPS and media[s.media].kind == "video":
            s.move = "in" if s.zoom < 1.02 else "out"      # 다가간 컷에서는 천천히 물러나 다음 컷과 크기 차이를 지킨다
            s.amount = float(np.clip(0.007 * s.frames / FPS, 0.015, 0.03))


# ---------------------------------------------------------------- 3. 설명 화면(B롤)으로 덮기

def cover(shots: list[Shot], a: int, b: int, new: Shot) -> list[Shot]:
    """a~b 프레임을 new 로 덮는다. 말소리는 그대로 이어지고 화면만 바뀐다."""
    out: list[Shot] = []
    done = False
    for s in shots:
        if s.end <= a or s.start >= b:
            if s.start >= b and not done:
                out.append(new)
                done = True
            out.append(s)
            continue
        if s.start < a:
            left = Shot(**{**s.__dict__})
            left.frames = a - s.start
            left.move, left.amount = "hold", 0.0
            out.append(left)
        if not done:
            out.append(new)
            done = True
        if s.end > b:
            right = Shot(**{**s.__dict__})
            right.src_in = s.src_in + (b - s.start) / FPS * s.speed
            right.start, right.frames = b, s.end - b
            right.trans, right.trans_frames = "cut", 0
            right.move, right.amount = "hold", 0.0
            out.append(right)
    if not done:
        out.append(new)
    new.start, new.frames = a, b - a
    for i, s in enumerate(out):                            # 전환할 여유가 없어진 곳은 그냥 컷으로
        if s.trans != "cut" and (i == 0 or out[i - 1] is new or s is new):
            s.trans, s.trans_frames = "cut", 0
    return out


def _no_flash(shots: list[Shot], a: int, b: int, room: float) -> tuple[int, int]:
    """덮을 구간 [a, b) 앞뒤에 0.6초도 안 되는 조각이 남으면 컷 경계까지 넓힌다 (room = 소재로 채울 수 있는 초). 모자라면 줄인다."""
    least = int(0.6 * FPS)
    before = max((s.start for s in shots if s.start <= a), default=0)
    if 0 < a - before < least and (b - before) / FPS <= room:
        a = before
    after = min((s.end for s in shots if s.end >= b), default=b)
    if 0 < after - b < least:
        b = after if (after - a) / FPS <= room else max(a + FPS, after - least)
    return a, b


def add_broll(shots: list[Shot], pieces: list[Piece], media: list[Media], ids: list[int], cv: Canvas,
              asked: list[dict] | None = None, log=print) -> list[Shot]:
    """말이 없는 영상·사진을 말 위에 얹는다.

    asked = [{"media", "length", "from", "at"(초) 또는 "sentence"(문장 번호)·"offset"(초)}] 로 자리를 직접 정할 수 있다."""
    total = shots[-1].end
    fo = Footage(media)
    if asked is not None:
        head = {}
        for p in pieces:
            head.setdefault(p.sentence, p.start)
        spots = [(int(float(x["at"]) * FPS) if x.get("sentence") is None else head.get(x["sentence"], total) + round(float(x["offset"]) * FPS),
                  int(float(x.get("length") or 2.4) * FPS), int(x["media"]), x) for x in asked]
    else:
        ids = [k for k in ids if media[k].grade >= 0.35]
        if not ids or total < 6 * FPS:
            return shots
        starts = [p.start for p in pieces]
        jumps = [s.start for s in shots[1:] if s.trans == "cut"]
        room = max(1, int(total / FPS / 6.5))              # 6.5초에 한 번꼴
        many = min(room, max(len(ids), min(room, 2 * len(ids)))) if len(ids) < room else room
        spots, last = [], int(2.2 * FPS)
        for k in range(many):
            ideal = int((k + 0.75) * total / many)
            want = int(np.clip(total / many * 0.42, 1.7 * FPS, 3.0 * FPS))
            near = [x for x in jumps if last <= x - int(0.4 * FPS) and x + int(1.2 * FPS) < total - int(1.4 * FPS)]
            at = min(near, key=lambda x: abs(x - ideal)) - int(0.4 * FPS) if near else None
            if at is None:
                near = [x for x in starts if last <= x < total - int(3.2 * FPS)]
                at = min(near, key=lambda x: abs(x - ideal)) if near else None
            if at is None or at < last:
                continue
            spots.append((at, want, ids[k % len(ids)], {}))
            last = at + want + int(2.2 * FPS)
    n = 0
    for at, length, k, h in spots:
        if not 0 <= k < len(media) or at >= total - 6:
            continue
        m = media[k]
        at, end = _no_flash(shots, at, at + max(10, min(length, total - at)),
                            1e9 if m.kind == "image" else m.duration - float(h.get("from") or 0))
        length = end - at
        src, sp, _ = fo.take(k, length / FPS, 1.0, h.get("from"), cv=cv)
        s = Shot(k, at, length, src, sp, frame=str(h.get("frame") or "auto"), why="설명 화면")
        s.move, s.amount = _photo_move(m, cv.aspect, length / FPS, n) if m.kind == "image" else \
            _video_move(m, src, src + length / FPS * sp, length / FPS)
        for t in shots:
            if t.start <= at < t.end:
                s.scene = t.scene
        shots = cover(shots, at, at + length, s)
        n += 1
    if n:
        log(f"설명 화면(B롤) {n}곳을 말 위에 얹었습니다")
    return shots


# ---------------------------------------------------------------- 전체

def build(order: list[Sentence], heard: dict[int, Listening], media: list[Media], *, voice_path: str = "", title: str = "",
          pace: str | float = "natural", cut_silence: float | None = None, frame: str = "auto", smooth: bool = True,
          broll: list[int] | None = None, broll_at: list[dict] | None = None, match: str = "auto",
          cv: Canvas = Canvas(), tail: float = TAIL, log=print) -> tuple[Timeline, np.ndarray, list[Piece]]:
    """(타임라인, 이어 붙인 목소리, 토막들)."""
    speed = PACE.get(str(pace), None)
    speed = float(speed if speed is not None else pace)
    pieces = cut_pieces(order, heard, speed, cut_silence, tail=tail, scenes={k: media[k].cuts for k in heard})
    if not pieces:
        raise ValueError("남길 말이 없습니다. (모든 문장이 빠졌거나 말소리를 찾지 못했습니다)")
    total = pieces[-1].start + pieces[-1].frames
    voice = splice(pieces, heard, total)
    shots, note = lay_shots(pieces, media, cv, frame, smooth)
    shots, black = fill_black(shots, media)
    if broll or broll_at:                                  # broll_at = [] 이면 넣지 않는다
        shots = add_broll(shots, pieces, media, broll or [], cv, broll_at, log)
    if match == "auto":
        exposure_match(shots, media, by_clip=True)
    tl = Timeline("talk", total, shots, title=title)
    tl.words, tl.breaks = spoken_words(pieces)
    used = {p.media for p in pieces}
    raw = sum(max(s.end for s in order if s.media == k) - min(s.start for s in order if s.media == k) for k in used)
    gone = [w for s in order for w in s.words if w.drop or not s.keep]
    saved = max(0.0, raw - total / FPS)
    tl.notes.append(f"말하는 구간 {raw:.1f}초 → {total / FPS:.1f}초 (쉼·군말·다시 말한 부분 {saved:.1f}초 덜어냄, 이은 자리 {len(pieces) - 1}곳)")
    if gone:
        tl.notes.append("뺀 말: " + ", ".join(dict.fromkeys(f"'{w.text}'({w.drop or '제외'})" for w in gone[:12] if w.text)))
    if black:
        tl.notes.append(f"원본에 끼어 있던 검은 화면 {black:.1f}초를 앞뒤 장면으로 메움")
        log(f"원본에 끼어 있던 검은 화면 {black:.1f}초를 앞뒤 장면으로 메웠습니다")
    if len(pieces) > 1:
        tl.notes.append(f"이음매: 그대로 {note['same']} · 움직임 잇기 {note['morph']} · 화면 크기 바꾸기 {note['punch']}")
    return tl, voice, pieces
