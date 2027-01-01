"""말이 없는 영상·사진 묶음의 편집 두뇌: 여행·일상·행사·공연 → 타임라인.

소리에 따라 세 가지로 편집한다.
- beat     : 배경음악이 있을 때. 컷이 박자에 딱 떨어지고, 조용한 곳은 길게 신나는 곳은 짧게.
- live     : 노래·연주처럼 현장 소리가 주인공일 때. 소리를 토막 내지 않고 길게 이어 가고, 소절 사이에서 부드럽게 넘어간다.
- natural  : 둘 다 아닐 때. 현장음 크기를 고르게 맞추고 겹쳐 이으며 차분하게.
공통: 찍은 순서대로, 흔들리거나 흐린 구간은 빼고, 같은 장면은 두 번 쓰지 않는다.
앨범을 찍은 옛 사진은 맨 앞에 두고, 네컷 사진은 같은 자리에서 한 칸씩 빠르게 넘긴다.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from datetime import datetime

import cv2
import numpy as np

from . import ff
from .audio import SR, decode, frame_db, noise_stats
from .camera import OPPOSITE, crop_need
from .config import Canvas
from .media import Media
from .music import Beats, analyze, tonality
from .plan_review import Footage, _photo_move, _video_move, exposure_match
from .plan_talk import same_frame
from .subtitles import token_times
from .timeline import FPS, Badge, Clip, Shot, Timeline
from .vision import best_windows, focus_point, gaussian_smooth, same_view, view_features

USABLE = 0.35
FLIP = 0.8                 # 네컷 사진 한 칸을 보여 주는 시간(초)
PICKED = -15.0             # 음악 위에 얹으려고 고른 현장 소리(웃음·말)의 크기 (LUFS)


@dataclass
class Sounding:
    """소재 하나의 소리 성격."""
    peak: float = -90.0            # dBFS
    floor: float = -90.0
    tone: float = 0.0              # 음악·노래다운 정도 (music.tonality)
    seconds: float = 0.0

    @property
    def live(self) -> bool:
        """노래·연주처럼 소리 자체가 볼거리인지. 반주가 깔려 있거나(바닥 소리가 큼) 아주 뚜렷한 노래."""
        return self.seconds >= 8 and self.peak > -34 and (self.tone >= 1.1 or (self.tone >= 0.95 and self.floor > -48))


def listen_all(media: list[Media]) -> dict[int, Sounding]:
    def one(m: Media) -> Sounding:
        if m.kind != "video" or not m.has_audio:
            return Sounding()
        try:
            x = decode(m.path, 22050, 1)
        except ff.FFmpegError:
            return Sounding()
        if len(x) < 22050 // 2:
            return Sounding()
        lo, hi = noise_stats(frame_db(x, 22050))
        return Sounding(hi, lo, tonality(x) if hi > -45 else 0.0, len(x) / 22050)

    return dict(zip([m.index for m in media], ff.parallel(one, media, workers=3)))


# ---------------------------------------------------------------- 순서

def _time_of(m: Media) -> float | None:
    s = m.created.strip()
    if not s:
        return None
    for f in ("%Y:%m:%d %H:%M:%S",):
        try:
            return datetime.strptime(s[:19], f).timestamp()
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(re.sub(r"(\.\d+)?Z$", "+00:00", s))
        return d.timestamp() if 2000 < d.year < 2100 else None
    except ValueError:
        return None


def _natural(name: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def shooting_order(media: list[Media]) -> tuple[list[int], dict[int, float]]:
    """찍은 순서. 시각이 없는 파일이 섞여 있으면 파일 이름 순서. 앨범을 찍은 옛 사진은 맨 앞. (순서, 시각들)"""
    old = [m for m in media if m.paper == "album"]
    if old and len(old) < len(media):
        (a, _), (b, at) = shooting_order(old), shooting_order([m for m in media if m.paper != "album"])
        return a + b, at
    at = {m.index: _time_of(m) for m in media}
    known = {k: v for k, v in at.items() if v is not None}
    files = len({m.origin if m.paper == "strip" else (m.index,) for m in media})          # 네컷 사진은 칸이 많아도 한 장
    if len(known) == len(media) and len(set(known.values())) > max(1, files // 2):
        return sorted(known, key=known.get), known
    return [m.index for m in sorted(media, key=lambda m: _natural(m.src.name))], known


# ---------------------------------------------------------------- 네컷 사진

def strips_in(media: list[Media], ids: list[int]) -> dict[int, list[int]]:
    """{첫 칸: 그 네컷 사진의 칸들}. 자리를 나눌 때는 첫 칸이 사진 전체를 대신한다."""
    lead: dict[int, int] = {}
    out: dict[int, list[int]] = {}
    for k in ids:
        if media[k].paper == "strip":
            out.setdefault(lead.setdefault(media[k].origin, k), []).append(k)
    return out


def _same_strip(a: Media, b: Media) -> bool:
    return a.paper == b.paper == "strip" and a.origin == b.origin


def _flip(shots: list[Shot], strips: dict[int, list[int]], beats=()) -> list[Shot]:
    """네컷 사진 자리를 칸 수만큼 나눈다. beats(초)가 있으면 박자에 맞춰 넘긴다."""
    whole: list[Shot] = []
    for s in shots:
        if whole and s.media in strips and whole[-1].media == s.media:       # 자리를 여러 개 받았으면 하나로 잇는다
            whole[-1].frames += s.frames
        else:
            whole.append(s)
    out = []
    for s in whole:
        parts = strips.get(s.media, [s.media])
        n = len(parts)
        marks = [s.start, *(round(b * FPS) for b in beats if s.start + 4 < b * FPS < s.end - 4), s.end]
        q = (len(marks) - 1) // n
        edges = [marks[i * q] for i in range(n)] + [s.end] if q else [s.start + round(s.frames * i / n) for i in range(n + 1)]
        for i, k in enumerate(parts):
            out.append(replace(s, media=k, start=edges[i], frames=edges[i + 1] - edges[i], **({"trans": "cut", "trans_frames": 0} if i else {})))
    return out


def _hold_strips(shots: list[Shot], media: list[Media], cv: Canvas, rows: list[dict] | None = None) -> None:
    """네컷 사진은 칸이 바뀌어도 크기·자리·밝기가 그대로여야 표정만 바뀌는 재미가 산다. 넘기는 내내 아주 천천히 다가간다."""
    i = 0
    while i < len(shots):
        j = i + 1
        while j < len(shots) and _same_strip(media[shots[j].media], media[shots[i].media]):
            j += 1
        run = [(s, media[s.media]) for s in shots[i:j]]
        if run[0][1].paper == "strip":
            need = max(crop_need(m, m.map_over(), m.faces, cv) for _, m in run)
            x = float(np.median([focus_point(m.map_over(), m.faces)[0] for _, m in run]))
            for n, (s, _) in enumerate(run):
                s.frame = f"fit:{need:.2f}" if s.frame == "auto" else s.frame
                s.focus = s.focus or (x, 0.5)
                if not (rows and rows[i + n].get("move")):               # 사람이 적은 움직임은 그대로 둔다
                    s.move, s.amount, s.zoom = "in", 0.015, s.zoom * 1.015 ** n
                s.gamma = float(np.median([q.gamma for q, _ in run]))
        i = j


# ---------------------------------------------------------------- 공통 도구

def _shot(m: Media, start: int, frames: int, src: float, sp: float, cv: Canvas, n: int, why: str) -> Shot:
    s = Shot(m.index, start, frames, src, sp, why=why)
    s.move, s.amount = _photo_move(m, cv.aspect, frames / FPS, n) if m.kind == "image" else \
        _video_move(m, src, src + frames / FPS * sp, frames / FPS)
    return s


def _scores(m: Media, length: float) -> list[float]:
    """이 소재에서 겹치지 않게 뽑을 수 있는 구간들의 점수 (좋은 순서)."""
    if m.kind == "image" or m.scan is None:
        return [0.45 + 0.4 * m.grade]
    most = max(2, int(m.duration // 7))                    # 같은 영상이 너무 자주 나오지 않게
    return [w.score for w in best_windows(m.scan, m.duration, length, limit=min(8, most), step=0.2)]


def _slots(parts: list[int], length: float) -> int:
    """네컷 사진 하나가 차지할 컷 자리 수."""
    return max(1, round(len(parts) * FLIP / length))


def _share(media: list[Media], ids: list[int], total: int, length: float, strips: dict[int, list[int]]) -> dict[int, int]:
    """컷 total 개를 소재마다 나눈다. 모두 한 번은 나오게 하고, 남는 자리는 다음으로 좋은 구간이 있는 소재에 준다.
    (성분표만 찍힌 소재처럼 두 번째 구간이 나쁘면 한 번만 쓰고, 길게 찍은 영상일수록 여러 번 쓴다)"""
    sc = {k: [0.95] * _slots(strips[k], length) if k in strips else _scores(media[k], length) for k in ids}
    got = {k: 0 for k in ids}
    tired = {k: 0.16 / max(1.0, media[k].duration / 12.0) for k in ids}
    for n in range(total):
        def value(k: int) -> float:
            i = got[k]
            if i >= len(sc[k]):
                return -9.0
            return sc[k][i] + (5.0 if i == 0 else 0.0) - tired[k] * i
        k = max(ids, key=value)
        if value(k) < 0.30:
            break
        got[k] += 1
    return got


def _gaps(order: list[int], at: dict[int, float]) -> set[tuple[int, int]]:
    """시간이 훌쩍 지난 사이 (20분 이상, 그리고 보통 간격의 4배 이상). 여기서는 겹치며 넘어간다."""
    d = [(a, b, at[b] - at[a]) for a, b in zip(order, order[1:]) if a in at and b in at]
    if not d:
        return set()
    mid = float(np.median([x[2] for x in d]))
    return {(a, b) for a, b, t in d if t > max(1200, 4 * mid)}


def _windows(fo: Footage, m: Media, lengths: list[float], first: bool, cv: Canvas) -> list[tuple[float, float, str]]:
    """소재 하나에서 컷 여러 개를 고르고 찍은 순서대로 늘어놓는다. [(원본 시작, 배속, 이유)]"""
    if len(lengths) == 1 or m.kind != "video":
        return [fo.take(m.index, L, first=first and i == 0, cv=cv) for i, L in enumerate(lengths)]
    got = [fo.take(m.index, max(lengths), cv=cv) for _ in lengths]
    got.sort(key=lambda g: g[0])
    return [(min(a, max(0.0, m.duration - L * sp)), sp, why) for (a, sp, why), L in zip(got, lengths)]


def _all_windows(fo: Footage, media: list[Media], line: list[int], lengths: list[float], has_lead: bool, cv: Canvas) -> list:
    """늘어놓은 소재(line)마다 원본 구간을 정한다. 맨 앞 컷을 먼저 고르고, 나머지는 소재별로 시간 순서대로."""
    out: list = [None] * len(line)
    if has_lead:
        out[0] = fo.take(line[0], lengths[0], first=True, cv=cv)
    for k in dict.fromkeys(line[int(has_lead):]):
        at = [i for i in range(int(has_lead), len(line)) if line[i] == k]
        for i, w in zip(at, _windows(fo, media[k], [lengths[i] for i in at], not has_lead and at[0] == 0, cv)):
            out[i] = w
    return out


def _hook(media: list[Media], ids: list[int], length: float, cv: Canvas) -> int | None:
    """맨 앞에 미리 보여 줄 소재: 가장 또렷하고 사람·움직임이 있는 것. 뒤에서 다른 구간이 또 나와야 하므로 넉넉히 긴 영상만."""
    ids = [k for k in ids[1:] if media[k].kind == "video" and media[k].duration >= 2.4 * length + 0.5]
    if not ids:
        return None

    def v(k: int) -> float:
        m, f = media[k], Footage(media)
        a, sp, _ = f.take(k, length, first=True, cv=cv)
        s = m.scan.idx(a, a + length * sp)
        act = float(np.clip(m.scan.action[s].mean() / 9.0, 0, 1))
        return f.score + 0.12 * act + 0.12 * (m.scan.face_ratio(a, a + length * sp) > 0.4)
    return max(ids, key=v)


# ---------------------------------------------------------------- 1. 배경음악에 맞춰

def _beats_until(b: Beats, total: float) -> list[float]:
    """영상이 끝날 때까지의 박자. 음악이 짧으면 되풀이되므로 박자도 이어서 센다."""
    p = b.period or 0.5
    grid = [float(t) for t in b.beats if t >= -1e-6]
    if len(grid) >= 6:
        while grid[-1] < total + 2 * p:
            grid.append(grid[-1] + p)
    return grid


def _beat_grid(b: Beats, total: float) -> list[float]:
    """컷이 들어갈 자리(초). 신나는 곳은 짧게, 조용한 곳은 길게. 첫 자리는 0."""
    p = b.period or 0.5
    step = min((k for k in (1, 2, 4, 8) if 1.15 <= k * p <= 2.7), key=lambda k: abs(k * p - 1.8), default=4)
    grid = _beats_until(b, total)
    if len(grid) < 6 or b.confidence < 0.25:               # 박자가 없는 음악
        n = max(1, round(total / 2.3))
        return [total * i / n for i in range(n)]
    bars = set(np.round(b.bars, 3))
    first = next((i for i, t in enumerate(grid) if round(t, 3) in bars), 0)
    base = grid[first]
    cuts, i = [0.0], first
    mid = float(np.median(b.energy)) if len(b.energy) else 0.5
    while i < len(grid):
        x = int((grid[i] % max(1.0, b.duration)) * 10)
        e = b.energy[x: x + int(step * p * 10) + 1] if len(b.energy) else []
        loud = float(np.mean(e)) if len(e) else mid
        k = step * 2 if loud < 0.55 * mid and step * 2 * p <= 4.2 else step
        if loud > 1.12 * mid and step >= 2 and step / 2 * p >= 0.85 and len(cuts) % 6 in (3, 4):
            k = step // 2                                  # 신나는 대목에서 가끔 빠르게
        i += k
        if i >= len(grid) or grid[i] - base > total - 1.0:
            break
        cuts.append(grid[i] - base)
    return cuts


def _beat(media: list[Media], order: list[int], at: dict[int, float], music: str, total: float, cv: Canvas,
          hook: bool, fixed: bool, strips: dict[int, list[int]], log) -> tuple[list[Shot], Beats, float]:
    b = analyze(music)
    from .music import _start_point

    start = _start_point(b)
    rel = Beats(b.bpm, b.beats[b.beats >= start] - start, b.bars[b.bars >= start] - start, b.confidence,
                b.energy[int(start * 10):], b.duration - start)
    cuts = _beat_grid(rel, total)
    need = lambda: sum(_slots(strips[k], total / len(cuts)) if k in strips else 1 for k in order)  # noqa: E731
    while not fixed and len(cuts) < need() and total < 60:           # 길이를 정하지 않았으면 모든 소재가 한 번은 나올 만큼
        total += rel.period * 4 if rel.period else 2.0
        cuts = _beat_grid(rel, total)
    edges = [round(t * FPS) for t in cuts] + [round(total * FPS)]
    edges = [e for i, e in enumerate(edges) if i == 0 or e - edges[i - 1] >= 8]
    n = len(edges) - 1
    avg = total / n
    lead = _hook(media, order, avg, cv) if hook and n > max(4, len(order)) else None
    count = _share(media, order, n - (lead is not None), avg, strips)
    if sum(count.values()) + (lead is not None) < n:       # 좋은 구간이 모자라면 억지로 채우지 않고 짧게 끝낸다
        n = sum(count.values()) + (lead is not None)
        edges = edges[: n + 1]
        if fixed:
            log(f"좋은 구간이 모자라 {edges[-1] / FPS:.0f}초로 줄였습니다")
    line = ([lead] if lead is not None else []) + [k for k in order for _ in range(count[k])]
    fo, shots = Footage(media), []
    picks = _all_windows(fo, media, line, [(e - a) / FPS for a, e in zip(edges, edges[1:])], lead is not None, cv)
    gaps = _gaps(order, at)
    for i, (a, e) in enumerate(zip(edges, edges[1:])):
        k = line[i]
        src, sp, why = picks[i]
        s = _shot(media[k], a, e - a, src, sp, cv, i, "맨 앞에 보여 줄 가장 좋은 장면" if i == 0 and lead is not None else f"박자에 맞춤 · {why}")
        if shots and (shots[-1].media, k) in gaps and s.frames > 24:
            s.trans, s.trans_frames = "dissolve", 8
        if shots and shots[-1].media == k and shots[-1].zoom < 1.05 and media[k].kind == "video":
            s.zoom, s.link = 1.18, True                    # 같은 영상이 이어지면 크기를 바꿔 다른 컷처럼
        shots.append(s)
    return _flip(shots, strips, _beats_until(rel, total) if b.confidence >= 0.25 else ()), b, start


# ---------------------------------------------------------------- 2. 공연·노래 (현장 소리가 주인공)

def sound_windows(m: Media, want: float, lo: float, hi: float, limit: int = 1, music: bool = True) -> list[tuple[float, float, float, list[float]]]:
    """소리가 이어지는 영상에서 떼어 쓰기 좋은 대목들 [(점수, 시작, 끝, 안쪽의 숨 쉬는 자리들)], 좋은 순서, 겹치지 않게.

    소절이 시작되기 직전에 들어가고 끝난 뒤에 나온다. music=False 면 화면이 좋은 곳을 더 본다."""
    step = 0.05 if m.duration < 400 else 0.1
    n = max(4, int(m.duration / step))
    t = np.arange(n) * step
    env = np.full(n, -60.0)
    points: dict[float, float] = {0.0: 0.4, float(m.duration): 0.4}
    if m.has_audio:
        x = decode(m.path, 22050, 1)
        e = gaussian_smooth(np.asarray(frame_db(x, 22050, step), float), 0.15 / step)
        env[: min(n, len(e))] = e[: n]
        r = int(1.2 / step)
        wide = np.array([env[max(0, i - r): i + r + 1].max() for i in range(n)])
        for i in range(2, n - 2):
            if env[i] <= env[i - 1] and env[i] < env[i + 1] and wide[i] - env[i] > 4.0:
                points[float(t[i])] = float(np.clip((wide[i] - env[i]) / 12, 0.2, 1))
        if music:
            b = analyze(x)
            for z in b.bars if b.confidence >= 0.3 else []:
                points[float(z)] = max(points.get(float(z), 0), 0.45)
    if m.scan is not None:
        for c in m.scan.cuts:
            points[float(c)] = 0.8
    if not music:
        for z in np.arange(1.0, m.duration, 1.0):
            points.setdefault(float(z), 0.2)
    level = np.clip((env - np.percentile(env, 10)) / max(3.0, np.percentile(env, 92) - np.percentile(env, 10)), 0, 1)
    ps = sorted((a, g) for a, g in points.items() if 0 <= a <= m.duration)
    at = [a for a, _ in ps]
    q = np.interp(t, m.scan.t, m.scan.quality) if m.scan is not None else np.ones(n)
    act = np.interp(t, m.scan.t, np.clip(m.scan.action / 9.0, 0, 1)) if m.scan is not None else np.zeros(n)
    face = np.interp(t, m.scan.st, [float(bool(f)) for f in m.scan.faces]) if m.scan is not None and len(m.scan.st) else np.zeros(n)
    each = 0.50 * q + 0.32 * level + 0.18 * face if music else 0.55 * q + 0.12 * level + 0.15 * face + 0.18 * act
    good, bad = np.cumsum(np.concatenate([[0], each])), np.cumsum(np.concatenate([[0], (q < 0.22).astype(float)]))
    want, lo, hi = min(want, m.duration), min(lo, m.duration), min(hi, m.duration)
    got = []
    for a, ga in ps:
        for z, gz in ps[bisect_left(at, a + lo - 0.01): bisect_right(at, a + hi + 0.01)]:
            i, j = int(a / step), min(n, int(z / step))
            if j <= i:
                continue
            k = min(j, i + int(3 / step))
            v = (good[j] - good[i]) / (j - i) - 0.8 * (bad[j] - bad[i]) / (j - i) + 0.12 * (good[k] - good[i]) / max(1, k - i)
            v += 0.10 * ga + 0.13 * gz - 0.10 * abs(z - a - want) / want
            v -= 0.04 * (a < 0.4) + 0.05 * (m.duration - z < 0.4 < m.duration - want)
            got.append((v, a, z))
    got.sort(reverse=True)
    out: list[tuple[float, float, float, list[float]]] = []
    for v, a, z in got:
        if all(z <= y0 + 0.3 or a >= y1 - 0.3 for _, y0, y1, _ in out):
            out.append((v, a, z, [p for p, g in ps if a + 2.4 < p < z - 2.4 and g >= 0.4]))
            if len(out) >= limit:
                break
    return out or [(0.0, 0.0, want, [])]


def even_volume(m: Media, a: float, z: float, want: float = -16.0) -> float:
    """원본 a~z 초의 음량을 want(LUFS)로 맞추는 배율. 너무 작거나 큰 소리를 억지로 키우지는 않는다."""
    got = ff.loudness(decode(m.path, SR, 2)[int(a * SR): int(z * SR)], SR)
    return 10 ** (float(np.clip(want - (got[0] if got else want), -12, 18)) / 20)


def _live(media: list[Media], order: list[int], ear: dict[int, Sounding], total: float, cv: Canvas, log) -> tuple[list[Shot], list[Clip], list[float]]:
    stars = [k for k in order if ear[k].live]
    w = {k: min(media[k].duration, 40) ** 0.7 * (0.4 + media[k].grade) for k in stars}
    cross = 14 if len(stars) > 1 else 0
    shots: list[Shot] = []
    clips: list[Clip] = []
    joins: list[float] = []
    at = 0
    for n, k in enumerate(stars):
        m = media[k]
        want = float(np.clip(total * w[k] / sum(w.values()), 6.0, 30.0))
        _, a, z, inside = sound_windows(m, want, 0.75 * want, 1.3 * want)[0]
        frames = max(20, int((z - a) * FPS))
        # 오래 이어지면 소절 사이에서 화면 크기를 바꿔 지루하지 않게 (카메라가 멈춰 있을 때만)
        still = m.scan is not None and float(np.median(m.scan.speed[m.scan.idx(a, z)])) < 0.06
        marks, last = [], a
        for p in inside if still else []:
            if p - last >= 4.0 and z - p >= 3.0:
                marks.append(p)
                last = p
        cuts = [0, *(int(round((p - a) * FPS)) for p in marks), frames]
        steps = np.arange(a, max(a + 0.5, z - 1.0), 2.0)
        frame = same_frame(m, [(float(q), float(min(z, q + 2.0))) for q in steps], cv, m.has_face)
        for i, (c, d) in enumerate(zip(cuts, cuts[1:])):
            s = Shot(k, at + c, d - c, a + c / FPS, 1.0, frame=frame, why="노래가 이어지는 대목" if i == 0 else "소절 사이에서 크기만 바꿈")
            s.zoom, s.link, s.sync = (1.22 if i % 2 else 1.0), i > 0, True
            if i == 0 and n > 0:
                s.trans, s.trans_frames = "dissolve", cross
            shots.append(s)
        vol = even_volume(m, a, z)
        pre, post = (0.35 if n else 0.0), (0.35 if n < len(stars) - 1 else 0.0)
        src = max(0.0, a - pre)
        clips.append(Clip(str(m.path), at / FPS - (a - src), src, min(m.duration - src, frames / FPS + (a - src) + post), vol,
                          0.7 if n else 0.15, 0.7 if post else 0.9))
        joins.append(at / FPS)
        at += frames
    log(f"노래·공연 소리를 살려 이어 붙였습니다 ({len(stars)}대목)")
    return shots, clips, joins


# ---------------------------------------------------------------- 3. 현장음 그대로

def _plain(media: list[Media], order: list[int], at: dict[int, float], ear: dict[int, Sounding], total: float, cv: Canvas,
           hook: bool, sound: bool, strips: dict[int, list[int]], log) -> tuple[list[Shot], list[Clip]]:
    def span(k: int) -> tuple[float, float, float]:
        """이 소재를 보여 줄 (가장 짧은, 알맞은, 가장 긴) 시간."""
        if k in strips:
            n = len(strips[k])
            return 0.5 * n, FLIP * n, 1.1 * n
        return (1.3, 2.3, 3.0) if media[k].kind == "image" else (1.4, 2.8, 3.8)

    while len(order) > 1 and sum(span(k)[0] for k in order) > total:             # 짧은 길이를 정했으면 덜 좋은 소재부터 뺀다
        drop = min(order, key=lambda k: media[k].grade)
        log(f"길이에 맞추려고 {drop + 1}번 소재를 뺐습니다")
        order = [k for k in order if k != drop]
    n = max(len(order), int(round(total / 2.6)))
    lead = _hook(media, order, 1.8, cv) if hook and len(order) > 4 and n > len(order) else None
    count = {**_share(media, order, n - (lead is not None), 2.6, strips), **{k: 1 for k in strips if k in order}}
    line = ([lead] if lead is not None else []) + [k for k in order for _ in range(count[k])]
    size = [1.9 if i == 0 and lead is not None else span(k)[1] for i, k in enumerate(line)]
    fit = total / sum(size)
    length = []
    for i, (k, L) in enumerate(zip(line, size)):
        m = media[k]
        if not (i == 0 and lead is not None):
            L = float(np.clip(L * fit, span(k)[0], span(k)[2]))
        if m.kind == "video":
            L = min(L, m.duration / (0.95 * line.count(k)), m.duration * 0.98)
        length.append(max(0.4, L))
    fo = Footage(media)
    picks = _all_windows(fo, media, line, length, lead is not None, cv)
    rows: list[list] = []                                  # [소재, 원본 시작, 배속, 길이, 이유]
    for i, (k, L, (src, sp, why)) in enumerate(zip(line, length, picks)):
        if i == 0 and lead is not None:
            why = "맨 앞에 보여 줄 가장 좋은 장면"
        x = rows[-1] if rows else None
        if x and x[0] == k and media[k].kind == "video" and not (i == 1 and lead is not None):
            join = src + L * sp - x[1]                     # 바로 이어지는 구간이면 자르지 않고 그대로 흐르게
            if 0 <= src - (x[1] + x[3] * x[2]) < 0.6 and abs(sp - x[2]) < 0.02 and join <= 7.5:
                x[3] = join / sp
                continue
        rows.append([k, src, sp, L, why])
    shots, pos = [], 0
    gaps = _gaps(order, at)
    for i, (k, src, sp, L, why) in enumerate(rows):
        m, f = media[k], max(12, int(round(L * FPS)))
        s = _shot(m, pos, f, src, sp, cv, i, why)
        if shots:
            if (shots[-1].media, k) in gaps or (m.kind == "image" and media[shots[-1].media].kind == "image"):
                s.trans, s.trans_frames = "dissolve", 10
            elif shots[-1].media == k and shots[-1].zoom < 1.05:
                s.zoom, s.link = 1.18, True
        shots.append(s)
        pos += f
    shots = _flip(shots, strips)
    clips = []
    if sound:
        for i, s in enumerate(shots):
            m = media[s.media]
            if m.kind != "video" or not m.has_audio or not 0.97 <= s.speed <= 1.03 or ear[s.media].peak < -58:
                continue
            vol = 10 ** (float(np.clip(-26.0 - ear[s.media].peak, -14, 16)) / 20)      # 크고 작은 현장음을 고르게
            pre = min(0.18, s.src_in) if i else 0.0
            post = min(0.18, max(0.0, m.duration - s.src_in - s.src_len)) if i + 1 < len(shots) else 0.0
            clips.append(Clip(str(m.path), s.t0 - pre, s.src_in - pre, s.frames / FPS + pre + post, vol, 0.3 if i else 0.1,
                              0.3 if i + 1 < len(shots) else 0.6))
            s.sound = vol
    return shots, clips


# ---------------------------------------------------------------- 전체

def auto_length(media: list[Media], ids: list[int], style: str, strips: dict[int, list[int]] | None = None) -> float:
    """소재 양에 어울리는 길이(초)."""
    strips = strips or {}
    if style == "live":
        return float(np.clip(sum(min(media[k].duration * 0.75, 22) for k in ids), 10, 45))
    cap = float(np.clip(36 / len(ids), 2.3, 24))           # 소재가 적으면 하나를 길게, 많으면 짧게
    s = sum(min(cap, max(1.4, 0.6 * m.duration)) * (0.5 + 0.5 * m.grade) if m.kind == "video" else FLIP * len(strips.get(m.index, ())) or 2.3
            for m in (media[k] for k in ids))
    return float(np.clip(s, 4, 60))


def _twins(media: list[Media], ids: list[int]) -> dict[int, int]:
    """연달아 찍은 비슷한 사진 가운데 덜 좋은 것 {뺄 사진: 남긴 사진}. 소재가 적으면 다 쓴다."""
    photos = [k for k in ids if media[k].kind == "image" and media[k].paper != "strip"]
    if len(ids) < 6 or len(photos) < 2:
        return {}
    feats = dict(zip(photos, ff.parallel(lambda k: view_features(cv2.imread(str(media[k].preview or media[k].path))), photos, workers=3)))
    out: dict[int, int] = {}
    for i, k in enumerate(photos):
        for q in photos[i + 1: i + 4]:
            if len(ids) - len(out) <= 5:
                return out
            if k not in out and q not in out and same_view(feats[k], feats[q]):
                worse, better = (q, k) if media[k].grade >= media[q].grade else (k, q)
                out[worse] = better
    return out


def build(media: list[Media], *, music: str = "", length: float | None = None, cv: Canvas = Canvas(), title: str = "",
          style: str = "auto", hook: bool = True, sound: bool = True, order: list[int] | None = None, match: str = "auto",
          chosen: list[dict] | None = None, log=print) -> Timeline:
    """chosen = 사람이 정한 컷들(edit.json 의 shots). 주면 그대로 만들고, beat 방식이면 컷만 가까운 박자에 맞춘다."""
    ids, at = shooting_order(media)
    if order:
        ids = [k for k in order if 0 <= k < len(media)]
    unused = {k: media[k].flaw or "화질이 낮음" for k in ids if media[k].grade < USABLE}
    if len(unused) == len(ids):
        unused = {}
    ids = [k for k in ids if k not in unused]
    if not chosen:
        unused.update({k: f"{q + 1}번과 거의 같은 사진" for k, q in _twins(media, ids).items()})
        ids = [k for k in ids if k not in unused]
        if unused:
            log("쓰지 않은 소재: " + ", ".join(f"{k + 1}번({why})" for k, why in sorted(unused.items())))
    strips = strips_in(media, ids)
    ids = [k for k in ids if media[k].paper != "strip" or k in strips]
    ear = listen_all(media)
    if style == "auto":
        style = "beat" if music else "live" if sound and any(ear[k].live for k in ids) else "natural"
    if chosen:
        return _chosen(media, chosen, ear, style, music, cv, title, sound, match, log)
    if style == "live":
        singing = [k for k in ids if ear[k].live] or ids
        total = length or auto_length(media, singing, style)
        for k in ids:
            if not ear[k].live and singing is ids:
                ear[k] = Sounding(-20, -30, 2.0, 99)
    else:
        total = length or auto_length(media, ids, style, strips)
    beats = start = None
    clips: list[Clip] = []
    if style == "beat" and music:
        shots, beats, start = _beat(media, ids, at, music, total, cv, hook, length is not None, strips, log)
    elif style == "live":
        shots, clips, _ = _live(media, ids, ear, total, cv, log)
    else:
        shots, clips = _plain(media, ids, at, ear, total, cv, hook, sound, strips, log)
    tl = _finish_plan(media, shots, clips, style, music, beats, start, title, match, len(ids), cv)
    seen = {x.media for x in shots}
    tl._unused = {**{k: "길이에 맞추려고 뺌" for k in ids if k not in seen}, **unused}
    return tl


def _finish_plan(media: list[Media], shots: list[Shot], clips: list[Clip], style: str, music: str, beats: Beats | None,
                 start: float | None, title: str, match: str, many: int, cv: Canvas, rows: list[dict] | None = None) -> Timeline:
    if match == "auto":
        exposure_match(shots, media, by_clip=style == "live")
    _hold_strips(shots, media, cv, rows)
    tl = Timeline("montage", shots[-1].end, shots, title=title, sound=clips)
    tl._style = style                                      # edit.json 에 적을 편집 방식 (저장되지 않음)
    tl.title_until = min(3.2, tl.frames / FPS * 0.4) if title else None
    tl.fade_out = 0.8 if style != "natural" else 0.5
    if music:
        tl.music = Clip(str(music), 0.0, 0.0 if start is None else float(start))
        tl._beats = beats                                  # 다시 재지 않게 (저장되지 않음)
    names = {"beat": "배경음악 박자에 맞춤", "live": "현장 노래·연주를 살림", "natural": "현장음을 살려 차분하게"}
    tl.notes.append(f"편집 방식: {names[style]} · 소재 {many}개 → 컷 {len(shots)}개, {tl.frames / FPS:.1f}초")
    if beats is not None:
        tl.notes.append(f"음악 {beats.bpm:.0f} BPM" + ("" if beats.confidence >= 0.25 else " (박자가 뚜렷하지 않아 고르게 나눔)"))
    return tl


def _sound_of(r: dict) -> float | None:
    """계획표의 sound: true·1 = 이 컷의 현장 소리를 또렷하게, false·0 = 끔(이름이 들릴 때), 0.5 = 절반."""
    v = r.get("sound")
    try:
        return None if v in (None, "") else float(np.clip(float(v), 0.0, 2.0))
    except (TypeError, ValueError):
        return None


def _said(r: dict, length: float, log=print) -> list[tuple[str, float, float]]:
    """계획표의 say: "까꿍!" 또는 [["하나", 0.2, 0.9], ["둘!", 1.5, 2.3]] (말, 컷이 시작되고 몇 초부터, 몇 초까지)."""
    v = r.get("say")
    rows = [v] if isinstance(v, list) and v and isinstance(v[0], str) else v if isinstance(v, list) else [[v]]
    out = []
    for x in rows:
        try:
            text, a, b = (*x, 0.12, length - 0.12)[:3] if len(x) == 1 else x
            if str(text or "").strip():
                out.append((str(text), max(0.0, float(a)), min(length, float(b))))
        except (TypeError, ValueError):
            log(f"⚠ 말 자막 {x!r} 을(를) 읽지 못해 건너뜁니다. [\"말\", 시작 초, 끝 초] 로 적어 주세요")
    return out


def _chosen(media: list[Media], rows: list[dict], ear: dict[int, Sounding], style: str, music: str, cv: Canvas, title: str,
            sound: bool, match: str, log) -> Timeline:
    """사람이 정한 컷 목록 그대로 타임라인을 만든다."""
    from .music import _start_point

    length = [float(np.clip(float(r.get("length") or 2.0), 0.3, 120.0)) for r in rows]
    edges = [0.0, *np.cumsum(length)]
    beats = start = None
    if style == "beat" and music:
        beats = analyze(music)
        start = _start_point(beats)
        if beats.confidence >= 0.25 and beats.period:      # 컷 자리를 가까운 박자로 (0.3초 안에서만)
            grid = [float(t) - start for t in beats.beats if t >= start - 1e-6]
            while grid and grid[-1] < edges[-1] + 1:
                grid.append(grid[-1] + beats.period)
            for i in range(1, len(edges)):
                near = min(grid, key=lambda g: abs(g - edges[i]), default=edges[i])
                if abs(near - edges[i]) <= 0.3 and near > edges[i - 1] + 0.25:
                    edges[i] = near
    shots: list[Shot] = []
    for i, r in enumerate(rows):
        m = media[r["media"]]
        a, e = round(edges[i] * FPS), round(edges[i + 1] * FPS)
        sp = 1.0 if r.get("speed") in (None, "") else float(r["speed"])
        sp = 0.0 if sp <= 0 else float(np.clip(sp, 0.3, 4.0))      # 0 = 그 순간에서 멈춘 화면
        src = 0.0 if m.kind == "image" else float(np.clip(float(r.get("from") or 0.0), 0.0, max(0.0, m.duration - 0.2)))
        if m.kind == "video" and src + (e - a) / FPS * sp > m.duration + 0.05:
            src = max(0.0, m.duration - (e - a) / FPS * sp)
            log(f"{i + 1}번 컷: 원본 끝에 맞춰 {src:.1f}초부터 씁니다")
        s = _shot(m, a, max(1, e - a), src, sp, cv, i, "지정한 구간")
        if sp == 0 and m.kind == "video":
            s.move, s.amount, s.stabilize, s.why = "in", 0.05, False, "그 순간에서 멈춤"
        s.zoom = float(np.clip(float(r.get("zoom") or 1.0), 1.0, 2.5))
        s.sync = style == "live"
        if re.fullmatch(r"fill|fit(:(0?\.\d+|1(\.0+)?))?", str(r.get("frame") or "")):
            s.frame = r["frame"]
        if r.get("move") in ("hold", *OPPOSITE):
            s.move = r["move"]
            s.amount = 0.0 if s.move == "hold" else s.amount or 0.06
        if r.get("amount") is not None:
            s.amount = float(np.clip(float(r["amount"]), 0.0, 0.8))
        if isinstance(r.get("focus"), list) and len(r["focus"]) == 2:
            s.focus = tuple(float(np.clip(float(v), 0, 1)) for v in r["focus"])
        if i and r.get("transition") in ("dissolve", "push_left", "push_right", "push_up", "dip"):
            s.trans, s.trans_frames = r["transition"], min(12, shots[-1].frames // 2, s.frames // 2)
        if shots and shots[-1].media == s.media and abs(shots[-1].src_in + shots[-1].src_len - s.src_in) < 0.06:
            s.link = True                                  # 원본이 그대로 이어진다
        shots.append(s)
    clips: list[Clip] = []
    want = [_sound_of(r) for r in rows]                    # 컷마다 정한 현장 소리. 안 정했으면 박자 방식은 끄고 나머지는 켠다
    if sound:
        i = 0
        while i < len(shots):                              # 이어지는 컷들은 소리를 끊지 않는다
            j = i + 1
            while j < len(shots) and shots[j].link and want[j] == want[i]:
                j += 1
            s, m = shots[i], media[shots[i].media]
            on = want[i] if want[i] is not None else float(style != "beat")
            if on > 0 and m.kind == "video" and m.has_audio and 0.97 <= s.speed <= 1.03:
                n = sum(x.frames for x in shots[i:j]) / FPS
                over = 0.35 if style == "live" else 0.06 if want[i] else 0.18        # 고른 소리는 앞뒤의 다른 말(이름)이 새지 않게 바짝
                pre = min(over, s.src_in) if i else 0.0
                post = min(over, max(0.0, m.duration - s.src_in - n)) if j < len(shots) else 0.0
                if style == "live":
                    vol = even_volume(m, s.src_in, s.src_in + n)
                elif want[i]:
                    vol = even_volume(m, s.src_in, s.src_in + n, PICKED)
                else:
                    vol = 10 ** (float(np.clip(-26.0 - ear[s.media].peak, -14, 16)) / 20)
                clips.append(Clip(str(m.path), s.t0 - pre, s.src_in - pre, n + pre + post, vol * on, 2 * over if i else 0.1,
                                  2 * over if post else 0.7))
            i = j
    tl = _finish_plan(media, shots, clips, style, music, beats, start, title, match, len({s.media for s in shots}), cv, rows)
    tl._rows = rows                                        # 사람이 적은 글·구도를 계획표에 그대로 남긴다 (저장되지 않음)
    for i, (s, r) in enumerate(zip(shots, rows)):
        if str(r.get("text") or "").strip():
            j = i + 1                                      # 네컷 사진이면 넘기는 동안, 짧은 컷이면 같은 영상이 이어지는 동안 계속 보인다
            while j < len(shots) and not rows[j].get("text") and (_same_strip(media[shots[j].media], media[s.media])
                                                                  or shots[j].media == s.media and shots[j - 1].t1 - s.t0 < 1.8):
                j += 1
            tl.badges.append(Badge(s.t0 + 0.12, shots[j - 1].t1 - 0.08, str(r["text"]), kind="note"))
        if str(r.get("big") or "").strip():                # 가운데 큰 글은 잠깐만. 마지막 컷이나 멈춘 화면이면 끝까지
            till = s.t1 if i == len(shots) - 1 or s.speed == 0 else min(s.t1, s.t0 + 1.2) - 0.03
            tl.badges.append(Badge(s.t0 + (0.04 if i else 0.0), till, str(r["big"]), kind="big"))
        for text, a, b in _said(r, s.frames / FPS, log):        # 이 컷에서 들리는 말의 자막
            tl.breaks.append(len(tl.words))
            tl.words += [(w.text, round(s.t0 + a + w.start, 3), round(s.t0 + a + w.end, 3)) for w in token_times(text, [], max(0.3, b - a))]
    heads = [i for i, r in enumerate(rows) if i and str(r.get("title") or "").strip()]
    for i, j in zip(heads, [*heads[1:], None]):            # 장 제목: 첫 제목만큼 보이고, 마지막 컷이면 끝까지
        end = tl.frames / FPS if i == len(rows) - 1 else min(shots[i].t0 + 3.2, shots[j].t0 if j else tl.frames / FPS)
        if 0 < shots[i].t1 - end < 2.0:                    # 같은 컷이 조금 남았으면 컷이 끝날 때까지
            end = shots[i].t1
        tl.badges.append(Badge(shots[i].t0 + 0.1, end, str(rows[i]["title"]), kind="title"))
        if tl.title_until is not None:
            tl.title_until = min(tl.title_until, shots[heads[0]].t0)
    return tl
