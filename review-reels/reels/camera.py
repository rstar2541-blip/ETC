"""가상 카메라: 컷마다 '무엇을, 얼마나 크게, 어떻게 움직이며' 보여 줄지를 프레임별 행렬로 만든다.

한 행렬 안에 세 가지를 합친다 (그림을 한 번만 변환해서 화질이 덜 떨어진다).
  1) 손떨림 보정  : 촬영한 카메라의 길(P)을 부드러운 길(S)로 바꾼다. 여백이 모자라면 덜 보정한다.
  2) 화면 맞추기  : 얼굴·제품이 잘리지 않게 자를 자리를 정하고, 필요하면 천천히 따라간다.
  3) 카메라 움직임 : 천천히 다가가기·물러나기·옆으로 가기. 컷 앞뒤에서 멈칫하지 않게 일정한 속도로.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Canvas
from .media import Media
from .timeline import FPS, Shot
from .vision import GRID, camera_path, focus_point, gaussian_smooth, importance_span

MAX_STAB_ZOOM = 1.10
OPPOSITE = {"in": "out", "out": "in", "left": "right", "right": "left", "up": "down", "down": "up"}


def ease(u: np.ndarray) -> np.ndarray:
    """일정한 속도. 컷과 컷 사이에서 느려지면 화면이 멈칫거려 보이므로, 끝만 아주 살짝 부드럽게."""
    u = np.clip(u, 0, 1)
    return 0.92 * u + 0.08 * u * u * (3 - 2 * u)


@dataclass
class View:
    """한 컷을 한 화면 크기에 그리는 방법."""

    mode: str                                 # fill | fit
    region: tuple[int, int, int, int]         # 캔버스 안에서 그림이 놓일 자리 x, y, w, h
    dec: tuple[int, int]                      # 원본을 읽을 크기
    mats: np.ndarray                          # (n, 2, 3) 읽은 그림 화소 → region 화소
    times: np.ndarray                         # (n,) 원본 시각(초)
    scale: float                              # 원본 대비 최대 확대 (1.5 = 1.5배로 키움)
    stab: str = ""                            # 손떨림 보정 방법 (리포트용)
    shake_before: float = 0.0                 # 화면 폭 대비 떨림 (보정 전/후)
    shake_after: float = 0.0
    extra: dict = field(default_factory=dict)
    turn: np.ndarray | None = None            # (n,) 사진의 입체 움직임 진행도 0~1


# ---------------------------------------------------------------- 어떤 틀로 보여 줄까

def crop_need(m: Media, imp: np.ndarray, faces: list, cv: Canvas) -> float:
    """잘리는 방향으로 원본의 몇 %를 보여 줘야 하는지 (꽉 채웠을 때 보이는 비율 ~ 1.0)."""
    r = m.aspect / cv.aspect                 # >1 이면 원본이 더 넓적하다
    q = max(r, 1 / max(r, 1e-6))
    shown = 1 / q                            # 꽉 채웠을 때 보이는 비율
    if q <= 1.13:
        return shown
    axis = "x" if r > 1 else "y"
    a, b = importance_span(imp, axis, 0.80)
    need = (b - a) + 0.06
    if faces:                                # 큰 얼굴들은 모두 화면에 있어야 한다
        big = max(f[2] * f[3] for f in faces)
        main = [f for f in faces if f[2] * f[3] > 0.3 * big]
        k, s = (0, 2) if axis == "x" else (1, 3)
        lo, hi = min(f[k] for f in main), max(f[k] + f[s] for f in main)
        need = max(min(need, shown), (hi - lo) * 1.25)
    need = min(1.0, max(shown, need))
    if m.kind == "video" and q <= 1.45:      # 살짝 다른 비율(3:4 등)은 자르는 편이 낫다
        return shown
    if need <= shown * 1.22:
        return shown
    return 1.0 if need > 0.88 else need


def choose_region(m: Media, imp: np.ndarray, faces: list, cv: Canvas, want: str = "auto") -> tuple[str, tuple[int, int, int, int]]:
    """fill(꽉 채우기) 또는 fit(흐린 배경 위). 중요한 부분이 잘리지 않는 한 크게 보여 준다."""
    W, H = cv.w, cv.h
    r = m.aspect / cv.aspect
    q = max(r, 1 / max(r, 1e-6))
    full = ("fill", (0, 0, W, H))
    lift = lambda h: int(min((H - h) * 0.10, 0.06 * H)) if cv.vertical else 0  # noqa: E731
    need = 1.0
    if want.startswith("fit:"):
        try:
            need = float(want.split(":")[1])
        except ValueError:
            pass
    if q <= 1.13 and need <= 0.9:                        # 화면과 같은 비율이어도 낮은 창으로 보여 달라고 적었으면 (가장자리에 있는 것을 가운데로)
        if cv.vertical:
            h = int(round(H * need / 2)) * 2
            return "fit", (0, (H - h) // 2 - lift(h), W, h)
        w = int(round(W * need / 2)) * 2
        return "fit", ((W - w) // 2, 0, w, H)
    if q <= 1.13 or want == "fill":
        return full
    if not want.startswith("fit"):
        need = crop_need(m, imp, faces, cv)
    if need <= 1.02 / q:
        return full
    if r > 1:
        w, h = W, min(H, int(round(W / (m.aspect * need) / 2)) * 2)
        return "fit", (0, (H - h) // 2 - lift(h), w, h)
    h, w = H, min(W, int(round(H * m.aspect / need / 2)) * 2)
    return "fit", ((W - w) // 2, 0, w, h)


CENTERS = 61


def _center_scores(p: np.ndarray, half: float) -> tuple[np.ndarray, np.ndarray]:
    """창(폭 2·half)의 가운데 후보마다 점수. 중요한 것을 많이 담고, 창 끝이 물건을 가르지 않을수록 높다."""
    p = p / max(1e-9, float(p.sum()))
    c = np.concatenate([[0], np.cumsum(p)])
    x = np.linspace(0, 1, len(c))
    cand = np.linspace(min(half, 0.5), max(1 - half, 0.5), CENTERS)
    lo, hi = np.maximum(0, cand - half), np.minimum(1, cand + half)
    got = np.interp(hi, x, c) - np.interp(lo, x, c)
    mid = (np.arange(len(p)) + 0.5) / len(p)
    mean = float((p * mid).sum())
    dens = np.convolve(np.pad(p, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid")
    dens = dens / max(1e-9, float(dens.max()))
    cut = np.where(lo > 0.015, np.interp(lo, mid, dens), 0) + np.where(hi < 0.985, np.interp(hi, mid, dens), 0)
    return cand, got - 0.06 * np.abs(cand - 0.5) - 0.08 * np.abs(cand - mean) - 0.13 * cut


def best_center(p: np.ndarray, half: float) -> float:
    """중요도(한 방향)를 가장 잘 담는 창의 가운데."""
    cand, v = _center_scores(p, half)
    return float(cand[int(np.argmax(v))])


def _best_path(ps: np.ndarray, half: float, step: float) -> np.ndarray:
    """표본마다 창 가운데를 고르되, 웬만하면 가만히 있고 꼭 필요할 때만 옮긴다 (동적 계획법).
    ps = (표본 수, 칸 수), step = 표본 사이 시간(초)."""
    rows = [_center_scores(p, half) for p in ps]
    cand = rows[0][0]
    S = np.stack([v for _, v in rows]) * step * 3        # 1초에 3번 볼 때를 기준으로 한 무게
    if len(S) == 1 or cand[-1] - cand[0] < 1e-6:
        return np.full(len(S), float(cand[int(np.argmax(S.sum(axis=0)))]))
    gap = np.abs(cand[:, None] - cand[None, :])
    move = 1.6 * gap + 6.0 * gap ** 2 + 0.05 * (gap > 1e-9)
    cost, back = -S[0], []
    for row in S[1:]:
        t = cost[None, :] + move                         # t[새 자리, 앞 자리]
        k = np.argmin(t, axis=1)
        back.append(k)
        cost = t[np.arange(len(cand)), k] - row
    i = int(np.argmin(cost))
    out = [i]
    for k in reversed(back):
        i = int(k[i])
        out.append(i)
    return cand[np.array(out[::-1])]


def crop_fitness(m: Media, a: float, b: float, cv: Canvas) -> float:
    """이 구간을 화면에 꽉 채웠을 때 중요한 것이 얼마나 온전히 담기는지 (대략 0~1)."""
    r = m.aspect / cv.aspect
    if 0.97 < r < 1.03:
        return 1.0
    imp = m.map_over(a, b)
    p, half = (imp.sum(axis=0), 0.5 / r) if r > 1 else (imp.sum(axis=1), 0.5 * r)
    return float(_center_scores(p, half)[1].max())


# ---------------------------------------------------------------- 손떨림 보정

@dataclass
class Path4:
    """구간의 카메라 길. p = 누적 (dx, dy, 회전, log확대), dx·dy 는 원본 폭 비율."""
    t0: float
    fps: float
    p: np.ndarray
    trust: np.ndarray

    def at(self, t: np.ndarray) -> np.ndarray:
        i = np.clip((t - self.t0) * self.fps, 0, len(self.p) - 1)
        return np.stack([np.interp(i, np.arange(len(self.p)), self.p[:, k]) for k in range(4)], axis=1)


def measure_path(m: Media, start: float, length: float) -> Path4 | None:
    """원본 프레임마다 카메라 위치를 잰다. 믿기 어려우면 None (보정하지 않음)."""
    if m.kind != "video" or m.info is None:
        return None
    if m.scan is not None and m.scan.dup_ratio > 0.2:      # 늘린 영상은 계단처럼 보여 보정이 오히려 떨린다
        return None
    p, trust = camera_path(m.path, m.info, start, length, m.info.fps)
    if len(p) < 5 or float(np.median(trust)) < 0.30:
        return None
    # 순간적으로 추정이 튄 프레임(빠르게 가림 등)은 앞뒤 속도로 메운다
    v = np.diff(p, axis=0)
    ok = trust[1:] >= 0.22
    sp = np.hypot(v[:, 0], v[:, 1])
    med = float(np.median(sp[ok])) if ok.any() else 0.0
    ok &= sp < max(0.02, 12 * med + 0.004)
    if ok.sum() >= 3 and not ok.all():
        idx = np.arange(len(v))
        for k in range(4):
            v[:, k] = np.interp(idx, idx[ok], v[ok, k])
        p = np.concatenate([[p[0]], p[0] + np.cumsum(v, axis=0)])
    return Path4(start, m.info.fps, p, trust)


def _smooth_candidates(P: np.ndarray, fps: float):
    """부드러운 길 후보. 앞쪽일수록 더 안정적(직선 = 등속으로 움직이는 삼각대)."""
    n = len(P)
    t = np.arange(n, dtype=np.float64)
    if n <= fps * 6:
        A = np.stack([np.ones(n), t], axis=1)
        coef, *_ = np.linalg.lstsq(A, P, rcond=None)
        yield "고정", A @ coef
        A = np.stack([np.ones(n), t, t * t], axis=1)
        coef, *_ = np.linalg.lstsq(A, P, rcond=None)
        yield "부드러운 이동", A @ coef
    for s in (1.2, 0.8, 0.55, 0.38, 0.26):
        if n > s * fps * 1.5:
            yield f"떨림 제거({s:g}초)", gaussian_smooth(P, s * fps)


def _bounds(sw, sh, rw, rh, s, D):
    """그림이 region 을 항상 덮게 하는 카메라 중심 범위. D = 프레임별 (dx, dy, 회전, log확대) 보정량(화소)."""
    c, n = np.abs(np.cos(D[:, 2])), np.abs(np.sin(D[:, 2]))
    k = 2 * s * np.exp(D[:, 3])
    hx, hy = (c * rw + n * rh) / k, (n * rw + c * rh) / k
    return (float((hx + D[:, 0]).max()), float((sw - hx + D[:, 0]).min()),
            float((hy + D[:, 1]).max()), float((sh - hy + D[:, 1]).min()))


def _need_zoom(sw, sh, rw, rh, s, D, limit: float) -> float | None:
    """보정량 D 를 넣어도 빈 곳이 안 생기는 가장 작은 추가 확대 (limit 를 넘으면 None)."""
    for e in np.arange(1.0, limit + 1e-6, 0.005):
        x0, x1, y0, y1 = _bounds(sw, sh, rw, rh, s * e, D)
        if x0 <= x1 + 1e-6 and y0 <= y1 + 1e-6:
            return float(e)
    return None


def _jitter(P: np.ndarray, fps: float) -> float:
    """빠른 떨림의 크기 (폭 비율, RMS)."""
    if len(P) < 5:
        return 0.0
    hp = P[:, :2] - gaussian_smooth(P[:, :2], 0.12 * fps)
    return float(np.sqrt((hp ** 2).sum(axis=1).mean()))


def _stabilize(P: np.ndarray, sw, sh, rw, rh, s, limit: float) -> tuple[np.ndarray, float, str]:
    """(보정량 D, 추가 확대, 방법). P 는 출력 프레임마다의 카메라 위치."""
    k = np.array([sw, sw, 1.0, 1.0])
    soft = min(limit, 1.06)
    best = None
    for lim in (soft, limit):
        for name, S in _smooth_candidates(P, FPS):
            D = (S - P) * k
            e = _need_zoom(sw, sh, rw, rh, s, D, lim)
            if e is not None:
                return D, e, name
            best = D
        if lim == limit:
            break
    if best is None:
        return np.zeros((len(P), 4)), 1.0, ""
    lo, hi = 0.0, 1.0                                    # 여백이 모자라면 할 수 있는 만큼만
    for _ in range(12):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _need_zoom(sw, sh, rw, rh, s, best * mid, limit) is not None else (lo, mid)
    D = best * lo
    return D, _need_zoom(sw, sh, rw, rh, s, D, limit) or 1.0, f"떨림 {lo * 100:.0f}%만 줄임" if lo > 0.05 else ""


# ---------------------------------------------------------------- 따라가기

def _follow(f: np.ndarray, dead: float, fps: float) -> np.ndarray:
    """촬영 감독처럼 따라가기: 대상이 가운데 구역(dead) 안에 있으면 가만히, 벗어나면 부드럽게 이동."""
    f = gaussian_smooth(f, 0.25 * fps)
    if f.max() - f.min() <= 2 * dead:
        return np.full(len(f), float(np.median(f)))
    c = np.empty(len(f))
    c[0] = float(np.median(f[: max(1, int(0.5 * fps))]))
    for i in range(1, len(f)):
        d = f[i] - c[i - 1]
        c[i] = c[i - 1] + (d - np.sign(d) * dead if abs(d) > dead else 0.0)
    return gaussian_smooth(c, 0.45 * fps)


# ---------------------------------------------------------------- 합치기

def plan_view(shot: Shot, m: Media, cv: Canvas, pre: int, post: int, path: Path4 | None = None, floor: float = 1.0) -> View:
    """컷 하나를 어떻게 그릴지. floor = 손떨림 보정용 확대를 적어도 이만큼 (이어지는 컷끼리 크기를 맞출 때)."""
    n = pre + shot.frames + post
    tl = np.arange(-pre, shot.frames + post) / FPS
    sw, sh = float(m.width), float(m.height)
    if m.kind == "video":
        times = np.clip(shot.src_in + tl * shot.speed, 0, max(0.0, m.duration - 0.5 / m.fps))
        if shot.speed >= 0.97 or m.scan is None or m.scan.dup_ratio <= 0.2:
            step = m.fps * shot.speed / FPS
            if step >= 0.97:                             # 보간하지 않을 때는 실제로 보이는 프레임 시각에 맞춘다
                times = np.round((times - shot.src_in) * m.fps) / m.fps + shot.src_in
        if m.cuts:                                       # 옆 장면의 프레임이 한순간이라도 비치지 않게 (전환 여분 포함)
            lo, hi = m.scene_at(shot.src_in + shot.src_len / 2)
            times = np.clip(times, lo + 0.1 / m.fps, max(lo + 0.1 / m.fps, hi - 0.9 / m.fps))
        a, b = float(times[0]), float(times[-1])
    else:
        times, a, b = np.zeros(n), 0.0, 0.0
    imp = m.map_over(a, b)
    faces = m.faces_over(a, b)
    if m.kind == "video" and m.scan is not None and m.scan.face_ratio(a, b) < 0.34:
        faces = []
    mode, region = choose_region(m, imp, faces, cv, shot.frame)
    rw, rh = region[2], region[3]
    s0 = max(rw / sw, rh / sh) * max(1.0, shot.zoom)

    # 1) 손떨림 보정
    D, extra, how, before, after = np.zeros((n, 4)), 1.0, "", 0.0, 0.0
    if path is not None and shot.stabilize and n >= 6:
        P = path.at(times)
        before = _jitter(P, FPS)
        limit = MAX_STAB_ZOOM if shot.zoom < 1.05 else 1.06
        D, extra, how = _stabilize(P, sw, sh, rw, rh, s0, limit)
        after = _jitter(P + D / np.array([sw, sw, 1, 1]), FPS)
        if before < 0.0004 and extra > 1.02:             # 원래 안정적인 컷은 건드리지 않는다
            D, extra, how, after = np.zeros((n, 4)), 1.0, "", before
    u = ease(np.arange(n) / max(1, n - 1))
    mo, turn = m.motion if m.kind == "image" else None, None
    if mo is not None:                                   # 입체로 움직이는 동안 사진 바깥이 보이지 않게
        turn = mo.turns(u, n / FPS, shot.move == OPPOSITE.get(mo.camera))
        extra = max(extra, mo.margin(turn))
    extra = max(extra, floor)
    s = s0 * extra

    # 2) 카메라 움직임 (확대율과 이동)
    amt = max(0.0, shot.amount) * (0.5 if mo is not None else 1.0)
    z = np.ones(n)
    pan = np.zeros((n, 2))
    if shot.move == "in":
        z = np.exp(np.log(1 + amt) * u)
    elif shot.move == "out":
        z = np.exp(np.log(1 + amt) * (1 - u))
    elif shot.move in ("left", "right", "up", "down"):
        axis = 0 if shot.move in ("left", "right") else 1
        size = (rw if axis == 0 else rh) / s
        room = (sw if axis == 0 else sh) - size          # 확대 없이 움직일 수 있는 거리
        if room < amt * size:
            z[:] = 1 + (amt * size - max(0.0, room)) / size
        d = (u - 1.0) * amt * size                       # 가장 좋은 구도(아래 3번)에서 끝나도록 옆에서 들어온다
        pan[:, axis] = d if shot.move in ("right", "down") else -d

    # 3) 어디를 볼까
    x0, x1, y0, y1 = _bounds(sw, sh, rw, rh, s, D)
    hx, hy = rw / (2 * s) / sw, rh / (2 * s) / sh        # 보이는 절반 크기 (비율)
    aim = (0.5, 0.45 if cv.vertical else 0.47) if mode == "fill" else (0.5, 0.5)
    follow = shot.focus is not None and isinstance(shot.focus[0], (tuple, list))
    if follow:                                           # 사람이 적은 길을 따라간다
        k = np.array(sorted(shot.focus), float)
        f = gaussian_smooth(np.stack([np.interp(tl, k[:, 0], k[:, d]) for d in (1, 2)], axis=1), 0.12 * FPS)
    elif shot.focus is not None:
        f = np.tile(np.array(shot.focus, float), (n, 1))
    elif faces and m.kind == "video" and m.scan is not None:
        sl = m.scan.sidx(a - 0.4, b + 0.4)
        st = m.scan.st[sl]
        pts = [(t, focus_point(m.scan.maps[sl][k], fs)) for k, (t, fs) in enumerate(zip(st, m.scan.faces[sl])) if fs]
        tt = np.array([p[0] for p in pts])
        f = np.stack([np.interp(times, tt, [p[1][k] for p in pts]) for k in range(2)], axis=1)
    elif faces:
        f = np.tile(np.array(focus_point(imp, sorted(faces, key=lambda q: -q[2] * q[3]))), (n, 1))
    else:
        f = np.tile(np.array([best_center(imp.sum(axis=0), hx), best_center(imp.sum(axis=1), hy)]), (n, 1))
        if m.kind == "video" and m.scan is not None and len(m.scan.st) and min(hx, hy) < 0.47:   # 자르면 피사체를 따라간다
            sl = m.scan.sidx(a - 0.2, b + 0.2)
            st, mp = m.scan.st[sl], m.scan.maps[sl]
            step = float(np.median(np.diff(st))) if len(st) > 1 else 0.33
            cs = np.stack([_best_path(mp.sum(axis=1), hx, step), _best_path(mp.sum(axis=2), hy, step)], axis=1)
            f = np.stack([np.interp(times, st, cs[:, k]) for k in range(2)], axis=1)
        aim = (0.5, 0.5)                                 # 창 전체로 고른 자리라 가운데에 둔다
    f = f * np.array([sw, sh]) + D[:, :2]                # 보정된 그림 위의 좌표로
    if m.kind == "video" and n > 1 and shot.focus is None:
        if faces:
            f = np.stack([_follow(f[:, 0], 0.10 * hx * sw, FPS), _follow(f[:, 1], 0.10 * hy * sh, FPS)], axis=1)
        else:
            f = gaussian_smooth(f, 0.4 * FPS)
    elif not follow:
        f = np.tile(f.mean(axis=0), (n, 1))
    c0 = np.stack([np.clip(f[:, 0] - (aim[0] - 0.5) * rw / s, x0, max(x0, x1)),
                   np.clip(f[:, 1] - (aim[1] - 0.5) * rh / s, y0, max(y0, y1))], axis=1)
    # 확대할 때는 보여 줄 점(얼굴·제품)이 화면에서 제자리에 있도록 그 점을 중심으로 커진다
    anchor = f if (faces or shot.focus is not None) else np.tile(
        np.array(focus_point(imp)) * np.array([sw, sh]) + D[:, :2].mean(axis=0), (n, 1))
    keep = np.clip(anchor, c0 - np.array([rw, rh]) / s * 0.42, c0 + np.array([rw, rh]) / s * 0.42)
    c = keep - (keep - c0) / z[:, None] + pan
    mx, my = rw / (2 * s) * (1 - 1 / z), rh / (2 * s) * (1 - 1 / z)   # 확대한 만큼 더 움직일 수 있다
    c[:, 0] = np.clip(c[:, 0], x0 - mx, np.maximum(x0, x1) + mx)
    c[:, 1] = np.clip(c[:, 1], y0 - my, np.maximum(y0, y1) + my)

    # 4) 행렬
    smax = float((s * z * np.exp(D[:, 3])).max())
    d = min(1.0, smax)
    dw, dh = max(2, int(round(sw * d / 2)) * 2), max(2, int(round(sh * d / 2)) * 2)
    kx, ky = dw / sw, dh / sh
    g = s * z * np.exp(D[:, 3])
    co, si = np.cos(D[:, 2]) * g, np.sin(D[:, 2]) * g
    ct = c - D[:, :2]
    M = np.zeros((n, 2, 3))
    M[:, 0, 0], M[:, 0, 1] = co / kx, -si / ky
    M[:, 1, 0], M[:, 1, 1] = si / kx, co / ky
    M[:, 0, 2] = rw / 2 - (co * ct[:, 0] - si * ct[:, 1]) - 0.5 + 0.5 * co / kx
    M[:, 1, 2] = rh / 2 - (si * ct[:, 0] + co * ct[:, 1]) - 0.5 + 0.5 * co / ky
    return View(mode, region, (dw, dh), M, times, smax, how, before, after, {"extra_zoom": round(extra, 3)}, turn)


def importance_on_canvas(view: View, m: Media, cv: Canvas, k: int) -> np.ndarray:
    """k번째 프레임에서 화면(GRID×GRID 칸)마다 얼마나 중요한 것이 있는지. 자막·강조 문구 자리를 고를 때 쓴다."""
    import cv2

    t = float(view.times[k])
    imp = m.map_over(t - 0.4, t + 0.4)
    faces = m.faces_over(t - 0.4, t + 0.4)
    big = imp / max(1e-9, float(imp.max()))
    if faces:
        big = big.copy()
        for (x, y, w, h) in faces[:6]:
            xs, xe = int(x * GRID), int(np.ceil((x + w) * GRID))
            ys, ye = int(y * GRID), int(np.ceil((y + h) * GRID))
            big[max(0, ys): ye, max(0, xs): xe] = 2.0
    dw, dh = view.dec
    x, y, rw, rh = view.region
    S = np.array([[dw / GRID, 0, dw / GRID / 2 - 0.5], [0, dh / GRID, dh / GRID / 2 - 0.5], [0, 0, 1]])
    R = np.array([[GRID / cv.w, 0, x * GRID / cv.w], [0, GRID / cv.h, y * GRID / cv.h], [0, 0, 1]])
    M = R @ np.vstack([view.mats[k], [0, 0, 1]]) @ S
    return cv2.warpAffine(big.astype(np.float32), M[:2], (GRID, GRID), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)
