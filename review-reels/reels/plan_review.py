"""리뷰 릴스의 편집 두뇌: 대본 + 음성 타이밍 + 소재 분석 → 타임라인.

편집자가 하는 판단을 규칙으로 옮겼다.
- 그림은 다음 말보다 3프레임쯤 먼저 바뀐다. 장면 안에서는 말이 끊기는 자리에서만 자른다.
- 한 컷은 1.2~3.5초. 짧은 영상을 억지로 늘이지 않고, 모자라면 다른 좋은 구간으로 채운다.
- 흔들리거나 초점이 나간 구간, 이미 쓴 구간은 피한다. 같은 클립이 이어지면 자르지 않고 그대로 흐르게 한다.
- 대부분은 그냥 컷. 이야기가 바뀌거나 사진이 이어질 때만 부드럽게 겹친다.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .camera import best_center, crop_fitness
from .config import Canvas
from .media import Media
from .narration import TURN, Take
from .phrase import Tok, phrase_points
from .subtitles import badge_time, clean_text, token_times
from .timeline import FPS, Badge, Clip, Shot, Timeline
from .vision import best_windows, importance_span, score_window

LEAD_IN = 0.12        # 첫 말이 나오기 전
TAIL = 0.6            # 마지막 말 뒤 여운
PICTURE_LEAD = 0.10   # 그림이 말보다 먼저 바뀌는 시간
MIN_SHOT = 0.9
IDEAL = 2.2
LONGEST = 4.6
BAD = 0.35            # 이보다 낮은 클립은 다른 소재가 있으면 쓰지 않는다
# 이런 이야기를 할 때는 성분표·라벨이 보여야 한다
LABEL = re.compile(r"성분|원재료|원료|영양|함량|칼로리|라벨|표기|유통기한|소비기한|\d+\s*(mg|g당|kcal|㎎|%)|무첨가|제로\s?슈가")


@dataclass
class SceneSpan:
    index: int
    a: float                     # 화면 시작·끝 (초)
    b: float
    tokens: list[Tok]            # 전체 시각 기준 단어
    media: list[int]
    text: str = ""
    emphasis: str = ""
    hints: list[dict] = field(default_factory=list)


@dataclass
class Slot:
    """컷 자리 하나 (아직 원본 구간을 정하지 않은 상태)."""
    media: int
    a: float
    b: float
    scene: int
    hint: dict = field(default_factory=dict)
    filler: bool = False
    detail: bool = False         # 같은 소재가 바로 이어짐 → 크기를 바꿔 보여 준다

    @property
    def length(self) -> float:
        return self.b - self.a


def slowest(m: Media) -> float:
    """이 소재를 어색하지 않게 늘일 수 있는 한계 (60프레임 촬영은 절반까지)."""
    if m.kind != "video":
        return 1.0
    return max(0.5, 30.0 / m.fps) if m.fps >= 47 else 0.85


# ---------------------------------------------------------------- 장면의 시간

def scene_spans(scenes, take: Take, jcut: float = 0.0, tail: float = TAIL) -> tuple[list[SceneSpan], float]:
    """장면마다 화면이 바뀌는 시각. (장면들, 전체 길이 초)"""
    v0 = LEAD_IN
    out: list[SceneSpan] = []
    for i, (sc, ln) in enumerate(zip(scenes, take.lines)):
        a = 0.0
        if i:
            prev = take.lines[i - 1]
            a = v0 + max(prev.end + 0.03, ln.start - PICTURE_LEAD)
            if jcut > 0:                                  # J컷: 말이 먼저, 그림이 나중
                a = min(v0 + ln.start + jcut - PICTURE_LEAD, v0 + ln.end - 0.6)
            a = max(a, out[-1].a + 0.5)
            out[-1].b = a
        rel = [(s - ln.start, e - ln.start, w) for s, e, w in ln.words]
        toks = [Tok(t.text, t.start + ln.start + v0, t.end + ln.start + v0)
                for t in token_times(sc.narration, rel, ln.end - ln.start)]
        out.append(SceneSpan(i, a, 0.0, toks, list(sc.media), clean_text(sc.narration), clean_text(sc.emphasis),
                             list(getattr(sc, "hints", None) or [])))
    total = v0 + take.lines[-1].end + tail
    frames = max(1, int(math.ceil(total * FPS)))
    out[-1].b = frames / FPS
    for s in out:                                         # 프레임에 맞춘다
        s.a = round(s.a * FPS) / FPS
    for x, y in zip(out, out[1:]):
        x.b = y.a
    return out, frames / FPS


# ---------------------------------------------------------------- 소재 쓸 수 있는 양

class Footage:
    """어떤 소재의 어느 구간을 이미 썼는지 기억하면서 좋은 구간을 골라 준다."""

    def __init__(self, media: list[Media]):
        self.media = media
        self.used: dict[int, list[tuple[float, float]]] = {}
        self.count: dict[int, int] = {}
        self.score = 1.0                 # 마지막으로 고른 구간의 점수

    def copy(self) -> "Footage":
        f = Footage(self.media)
        f.used, f.count = {k: list(v) for k, v in self.used.items()}, dict(self.count)
        return f

    def longest(self, k: int) -> float:
        """안 쓴 부분에서 이어 쓸 수 있는 가장 긴 길이(초, 화면 시간)."""
        m = self.media[k]
        if m.kind != "video":
            return 4.0 if self.count.get(k, 0) == 0 else 2.6
        edges = [0.0, *(m.scan.cuts if m.scan else []), m.duration]
        best = 0.0
        for lo, hi in zip(edges, edges[1:]):
            free = [(lo, hi)]
            for x0, x1 in self.used.get(k, []):
                nxt = []
                for a, b in free:
                    if x1 <= a or x0 >= b:
                        nxt.append((a, b))
                    else:
                        nxt += [(a, x0)] if x0 - a > 0.3 else []
                        nxt += [(x1, b)] if b - x1 > 0.3 else []
                free = nxt
            best = max([best, *(b - a for a, b in free)])
        return best / slowest(m)

    def around(self, k: int, near: float, need: float) -> float | None:
        """near 초의 순간이 들어 있으면서 덜 흔들리고 선명한 구간의 시작. 마땅한 곳이 없으면 None."""
        m = self.media[k]
        lo, hi = m.scene_at(min(max(0.0, near), max(0.0, m.duration - 0.05)))
        if m.scan is None or hi - lo < need:
            return None

        def worth(a):
            over = sum(max(0.0, min(a + need, x1) - max(a, x0)) for x0, x1 in self.used.get(k, []))
            return score_window(m.scan, a, a + need) - 1.2 * over / need - 0.25 * abs((near - a) / need - 0.4)

        starts = np.clip(np.arange(near - 0.85 * need, near - 0.05 * need + 1e-6, 0.1), lo, hi - need)
        a = max(starts, key=worth)
        return float(a) if worth(a) > 0.25 else None

    def take(self, k: int, length: float, speed: float = 1.0, at: float | None = None, after: float | None = None,
             first: bool = False, label: bool = False, cv: Canvas | None = None, near: float | None = None) -> tuple[float, float, str]:
        """(원본 시작, 배속, 이유). length = 화면에 보일 초, label = 성분표가 보여도 좋은 이야기.
        at = 정확히 이 시각부터, near = 이 시각이 보이는 구간."""
        m = self.media[k]
        self.count[k] = self.count.get(k, 0) + 1
        self.score = m.grade if m.kind != "video" else 0.6
        if m.kind != "video":
            return 0.0, 1.0, "사진"
        need = length * speed
        used = self.used.setdefault(k, [])
        if at is not None:
            a = max(0.0, min(float(at), max(0.0, m.duration - need)))
            used.append((a, a + need))
            return a, speed, "지정한 구간"
        if near is not None and (a := self.around(k, float(near), need)) is not None:
            used.append((a, a + need))
            self.score = float(np.clip(score_window(m.scan, a, a + need), 0, 1))
            return a, speed, "대본이 고른 순간"
        wins = best_windows(m.scan, m.duration, need, used, limit=10, label=label) if m.scan else []
        if not wins:
            used.append((0.0, min(need, m.duration)))
            return 0.0, max(slowest(m), min(speed, m.duration / max(0.1, length))), "처음부터"

        def worth(w):
            v = w.score
            if after is not None:                          # 같은 클립이 다시 나올 때는 시간 순서대로
                v -= 0.12 if w.start < after - 0.2 else 0.0
            if cv is not None:                             # 화면에 온전히 담기는 구간
                v += (0.45 if first else 0.30) * min(0.0, crop_fitness(m, w.start, w.end, cv) - 0.95)
            if first:                                      # 첫 화면은 표지이기도 하다
                v += 0.25 * score_window(m.scan, w.start, min(w.end, w.start + 0.35))
            return v

        w = max(wins, key=worth)
        self.score = float(np.clip(w.score, 0, 1))
        a, b = w.start, w.end
        if b - a < need - 0.02:                            # 모자라면 느리게 (한계까지만)
            speed = max(slowest(m) * min(1.0, speed), (b - a) / length)
        used.append((a, b))
        return a, speed, "선명하고 안정적인 구간" if w.score > 0.75 else "쓸 만한 구간"


# ---------------------------------------------------------------- 장면을 컷으로 나누기

def split_scene(length: float, points: list[tuple[float, float]], limits: list[float], want: int) -> list[tuple[float, list[float]]]:
    """장면(length 초)을 자르는 방법들 [(어색함, 자를 시각들)]. 컷 수마다 가장 자연스러운 것 하나씩.

    points = (시각, 자르기 좋은 정도), limits = 순서대로 쓸 소재의 최대 길이, want = 보여 주고 싶은 소재 수."""
    ts = sorted({round(t, 3): g for t, g in points if MIN_SHOT * 0.8 <= t <= length - MIN_SHOT * 0.8}.items())
    ts = [*ts, (length, 1.0)]
    INF = float("inf")

    def shot_cost(d: float, lim: float) -> float:
        c = ((d - IDEAL) / (1.1 if d < IDEAL else 1.7)) ** 2 * 0.6
        if d < MIN_SHOT:
            c += 4 + (MIN_SHOT - d) * 10
        if d > LONGEST:
            c += (d - LONGEST) * 3
        if d > lim:
            c += 1.5 + (d - lim) * 6
        return c

    out = []
    for n in range(1, min(len(limits), max(1, int(length / MIN_SHOT))) + 1):
        # dp[i] = i번 후보에서 j번째 컷이 끝날 때의 최소 비용
        dp = [shot_cost(t, limits[0]) for t, _ in ts]
        back = [[-1] * len(ts)]
        for j in range(1, n):
            nd, bk = [INF] * len(ts), [-1] * len(ts)
            for i, (t, _g) in enumerate(ts):
                for p in range(i):
                    if dp[p] >= INF:
                        continue
                    c = dp[p] + (1 - ts[p][1]) * 1.1 + shot_cost(t - ts[p][0], limits[j])
                    if c < nd[i]:
                        nd[i], bk[i] = c, p
            dp = nd
            back.append(bk)
        if dp[-1] >= INF:
            continue
        cuts, i = [], len(ts) - 1
        for j in range(n - 1, 0, -1):
            i = back[j][i]
            cuts.append(ts[i][0])
        out.append((dp[-1] + 1.1 * max(0, want - n) + 0.35 * max(0, n - want), cuts[::-1]))
    return out or [(0.0, [])]


def _similar(a: Media, b: Media) -> float:
    """두 소재의 밝기·색이 얼마나 비슷한지 0~1."""
    if a.tone is None or b.tone is None:
        return 0.5
    d = np.abs(np.asarray(a.tone, float) - np.asarray(b.tone, float))
    return float(np.exp(-d.mean() / 28.0))


def lay_slots(spans: list[SceneSpan], media: list[Media], cv: Canvas = Canvas(), log=print) -> list[Slot]:
    """장면마다 어떤 소재를 몇 초씩 보여 줄지."""
    fo = Footage(media)
    usable = [m.index for m in media if m.grade >= BAD]
    asked = {k for s in spans for k in s.media}
    slots: list[Slot] = []
    for s in spans:
        ids = list(dict.fromkeys(k for k in s.media if 0 <= k < len(media))) or usable[:1] or [0]
        ok = [k for k in ids if media[k].grade >= BAD]
        for k in ids:
            if k not in ok and (ok or len(usable) > 0):
                log(f"  장면 {s.index + 1}: {k + 1}번 소재는 {media[k].flaw or '화질이 낮음'} → 쓰지 않습니다")
        ids = ok or sorted(usable, key=lambda k: (fo.count.get(k, 0), k in asked, -media[k].grade))[:1] or ids
        length = s.b - s.a
        # 순서: 대본이 정한 소재 → 같은 소재의 다른 구간 → 비슷한 다른 소재
        room = {k: fo.longest(k) for k in range(len(media))}
        order = list(ids)
        limits = [max(0.3, room[k]) for k in order]
        for k in ids:
            m = media[k]
            if m.kind == "video" and m.duration - min(room[k], length / max(1, len(ids))) * slowest(m) > MIN_SHOT + 0.4:
                order.append(k)
                limits.append(max(0.3, (m.duration - length / 2) * 0.9))
            elif m.kind == "image" and length / len(ids) > 3.0:
                order.append(k)
                limits.append(2.6)
        rest = [k for k in usable if k not in ids and room[k] >= MIN_SHOT]
        rest.sort(key=lambda k: (fo.count.get(k, 0), 0 if k not in asked else 1, -_similar(media[k], media[ids[-1]]) - media[k].grade))
        n_script = len(order)
        for k in rest[:3]:
            order.append(k)
            limits.append(room[k])
        pts = [(max(0.0, t - 0.07 - s.a), g) for t, g in phrase_points(s.tokens)]
        pts += [(x, 0.0) for x in np.arange(MIN_SHOT, length - MIN_SHOT + 1e-6, 0.3) if all(abs(x - p) > 0.12 for p, _ in pts)]
        label = LABEL.search(s.text) is not None
        fixed = [float(h["cut"]) for h in s.hints if h.get("cut")]
        best = None
        for cost, cuts in [(0.0, fixed)] if fixed else split_scene(length, pts, limits, len(ids)):
            edges = [s.a, *(s.a + round(c * FPS) / FPS for c in cuts), s.b]
            trial, picks = fo.copy(), []
            for j, (a, b) in enumerate(zip(edges, edges[1:])):
                k = order[min(j, len(order) - 1)]
                hint = next((h for h in s.hints if h.get("media") == k and h not in [p[3] for p in picks]), {})
                _, sp, _ = trial.take(k, b - a, at=hint.get("at"), near=hint.get("near"), label=label, first=not slots and j == 0, cv=cv)
                cost += (b - a) / length * (2.6 * (1 - min(1.0, trial.score)) + 3.0 * max(0.0, 1 - sp))
                picks.append((k, a, b, hint, j >= n_script))
            if best is None or cost < best[0] - 1e-6:
                best = (cost, picks, trial)
        _, picks, fo = best
        seen: set[int] = set()
        for k, a, b, hint, filler in picks:
            slots.append(Slot(k, a, b, s.index, hint, filler))
            if filler and k not in seen:
                log(f"  장면 {s.index + 1}: 화면이 모자라 {k + 1}번 소재로 이어 붙였습니다")
            seen.add(k)
    return merge_same(slots, media)


def merge_same(slots: list[Slot], media: list[Media]) -> list[Slot]:
    """같은 소재가 바로 이어지면: 충분히 길면 자르지 않고 그대로 흐르게, 아니면 크기를 바꿔 다른 컷처럼."""
    out: list[Slot] = []
    for s in slots:
        if out and out[-1].media == s.media and not s.hint and not out[-1].hint:
            m, both = media[s.media], out[-1].length + s.length
            edges = [0.0, *(m.scan.cuts if m.scan else []), m.duration]
            room = max(b - a for a, b in zip(edges, edges[1:])) if m.kind == "video" else 4.0
            if both <= min(LONGEST, room):
                out[-1].b = s.b
                continue
            s.detail = not out[-1].detail
        out.append(s)
    return out


# ---------------------------------------------------------------- 움직임 · 전환 · 색

def _photo_move(m: Media, cv_aspect: float, length: float, nth: int) -> tuple[str, float]:
    """사진에 줄 움직임. 화면보다 넓은(긴) 사진은 훑으며 보여 주되, 훑는 동안에도 주인공(제품)이 잘리지 않을 만큼만 움직인다.
    그럴 자리가 없으면 다가가기·물러나기를 번갈아 쓴다. 맨 처음 컷(표지)은 늘 가장 좋은 구도에서 시작해 다가간다."""
    amt = float(np.clip(0.028 * length, 0.035, 0.10))
    r = m.aspect / cv_aspect
    if nth and not m.has_face and m.imp is not None and (1.25 < r < 2.2 or r < 0.8):
        axis, shown = (0, 1 / r) if r > 1 else (1, r)
        c = best_center(m.imp.sum(axis=axis), shown / 2)
        a, b = c - shown / 2, c + shown / 2                          # 좋은 구도로 보이는 범위. 그 앞뒤에 남은 자리에서 들어온다
        p, q = importance_span(m.imp, "x" if axis == 0 else "y", 0.7)
        before, after = min(a, b - q + 0.05 * shown), min(1 - b, p - a + 0.05 * shown)
        go = min(0.09 * length, max(before, after) / shown)          # 1초에 화면의 9% 까지
        if go >= 0.03:
            return (("right" if before >= after else "left") if axis == 0 else ("down" if before >= after else "up")), float(go)
    return ("in" if nth % 2 == 0 else "out"), amt


def _video_move(m: Media, a: float, b: float, length: float) -> tuple[str, float]:
    """삼각대처럼 멈춰 있는 영상에만 아주 천천히 다가간다. 손으로 찍은 움직임은 그대로 둔다."""
    if m.scan is None:
        return "hold", 0.0
    s = m.scan.idx(a, b)
    if float(np.median(m.scan.speed[s])) < 0.05 and length >= 1.3:
        return "in", float(np.clip(0.014 * length, 0.02, 0.05))
    return "hold", 0.0


def exposure_match(shots: list[Shot], media: list[Media], by_clip: bool = False) -> int:
    """다른 컷보다 눈에 띄게 어둡거나 밝은 컷만 살짝 맞춘다 (색은 건드리지 않음). 고친 수를 돌려준다.
    by_clip = 같은 소재는 어느 구간이든 같은 값으로 (이어지는 화면의 밝기가 컷마다 달라지지 않게)."""
    mid = []
    for s in shots:
        m = media[s.media]
        t = m.tone_over(s.src_in, s.src_in + s.src_len) if m.kind == "video" and not by_clip else m.tone
        mid.append(float(np.clip(t[1], 6, 249)) if t is not None else np.nan)
    v = np.array(mid)
    if np.isnan(v).any() or len(v) < 3:
        return 0
    ref = float(np.average(np.log(v), weights=[s.frames for s in shots]))
    n = 0
    for s, x in zip(shots, v):
        d = math.log(x) - ref
        if x < 70 and d < -0.45:                           # 확실히 어두운 컷
            s.gamma = float(np.clip(1 + 0.32 * (-d - 0.25), 1.0, 1.18))
        elif x > 205 and d > 0.45:                         # 하얗게 날아가는 컷
            s.gamma = float(np.clip(1 - 0.25 * (d - 0.25), 0.88, 1.0))
        n += abs(s.gamma - 1) > 0.01
    return n


def choose_transitions(shots: list[Shot], spans: list[SceneSpan], media: list[Media], mode: str) -> None:
    """mix = 자연스럽게(대부분 컷) · fade = 장면마다 겹치기 · slide = 장면마다 밀기 · none = 컷만."""
    if mode == "none":
        return
    starts = {s.index: s for s in spans}
    want: list[tuple[float, int, str, int]] = []
    for i in range(1, len(shots)):
        a, b = shots[i - 1], shots[i]
        ma, mb = media[a.media], media[b.media]
        new_scene = a.scene != b.scene
        room = min(a.frames, b.frames)
        if room < 20:
            continue
        if mode == "fade":
            if new_scene:
                want.append((9, i, "dissolve", 10))
            continue
        if mode == "slide":
            if new_scene:
                want.append((9, i, "push_left", 9))
            continue
        turn = new_scene and TURN.match(starts[b.scene].text) is not None
        photos = ma.kind == "image" and mb.kind == "image"
        if turn:
            want.append((3.0, i, "dissolve", 10))
        elif a.media == b.media and abs(a.zoom - b.zoom) < 0.1:
            want.append((2.5, i, "dissolve", 8))           # 같은 그림이 튀어 보이지 않게
        elif photos:
            want.append((2.0, i, "dissolve", 8))
        elif new_scene and b.scene == len(spans) - 1:
            want.append((1.0, i, "dissolve", 9))           # 마무리 인사로 부드럽게
    cap = len(want) if mode in ("fade", "slide") or all(m.kind == "image" for m in media) else max(1, round(0.34 * (len(shots) - 1)))
    for _, i, kind, n in sorted(want, reverse=True)[:cap]:
        shots[i].trans, shots[i].trans_frames = kind, min(n, shots[i].frames // 2, shots[i - 1].frames // 2)


# ---------------------------------------------------------------- 전체

def build(scenes, take: Take, media: list[Media], *, voice_path: str = "", transition: str = "mix", frame: str = "auto",
          original_audio: float = 0.0, speed: float = 1.0, jcut: float = 0.0, tail: float = TAIL, title: str = "",
          match: str = "auto", cv: Canvas = Canvas(), log=print) -> tuple[Timeline, list[SceneSpan]]:
    spans, total = scene_spans(scenes, take, jcut, tail)
    frames = int(round(total * FPS))
    slots = lay_slots(spans, media, cv, log)
    fo = Footage(media)
    shots: list[Shot] = []
    last_at: dict[int, float] = {}
    photo_n = 0
    for i, sl in enumerate(slots):
        m = media[sl.media]
        a_f, b_f = int(round(sl.a * FPS)), int(round(sl.b * FPS))
        length = (b_f - a_f) / FPS
        h = sl.hint
        sp = float(h.get("speed") or 1.0) * speed
        src, sp, why = fo.take(sl.media, length, sp, h.get("at"), last_at.get(sl.media), first=i == 0,
                               label=LABEL.search(spans[sl.scene].text) is not None, cv=cv, near=h.get("near"))
        last_at[sl.media] = src + length * sp
        s = Shot(sl.media, a_f, b_f - a_f, src, sp, frame=str(h.get("frame") or frame), scene=sl.scene, why=why)
        if m.kind == "image":
            s.move, s.amount = _photo_move(m, cv.aspect, length, photo_n)
            photo_n += 1
        else:
            s.move, s.amount = _video_move(m, src, src + length * sp, length)
        if sl.detail:
            sharp = min(m.width / cv.full.w, m.height / cv.full.h)
            s.zoom = 1.28 if sharp > 0.6 else 1.18
            s.why += " · 가까이"
        if h.get("zoom"):
            s.zoom = float(np.clip(float(h["zoom"]), 1.0, 2.5))
        if h.get("move"):
            s.move = str(h["move"])
            s.amount = s.amount or 0.05
        if isinstance(h.get("focus"), (list, tuple)) and len(h["focus"]) == 2:
            s.focus = (float(h["focus"][0]), float(h["focus"][1]))
        if i == 0 and s.move == "hold" and m.scan is not None and float(np.median(m.scan.speed[m.scan.idx(src, src + length)])) < 0.12:
            s.move, s.amount = "in", 0.04                  # 첫 컷은 살짝 다가가며 시선을 끈다
        shots.append(s)
    choose_transitions(shots, spans, media, transition)
    n = exposure_match(shots, media) if match == "auto" else 0
    if n:
        log(f"밝기 맞춤: 다른 컷보다 어둡거나 밝은 컷 {n}개를 살짝 조정")

    tl = Timeline("review", frames, shots, title=title)
    for s in spans:
        tl.breaks.append(len(tl.words))
        tl.words += [(t.text, t.start, t.end) for t in s.tokens]
    if voice_path:
        tl.voice = [Clip(voice_path, LEAD_IN, fade_in=0.0, fade_out=0.02)]
    if original_audio > 0:
        for s in shots:
            m = media[s.media]
            if m.kind == "video" and m.has_audio and 0.97 <= s.speed <= 1.03:
                s.sound = original_audio
                tl.sound.append(Clip(str(m.path), s.t0, s.src_in, s.frames / FPS, original_audio, 0.04, 0.06))
    for s in spans:
        if s.emphasis:
            a, b = badge_time(s.emphasis, s.tokens, s.a, s.b)
            if b - a > 0.4:
                tl.badges.append(Badge(a, b, s.emphasis))
    return tl, spans
