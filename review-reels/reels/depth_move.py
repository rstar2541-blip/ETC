"""사진에 입체적인 움직임 입히기: Wan 2.2 가 만든 영상에서 '움직임'만 배워 원본 사진의 화소를 옮긴다.

AI 영상을 그대로 쓰면 상품의 글자·색·모양이 조금씩 바뀐다 (실제 시험에서 병에 없던 과일과 라벨이 생겼다). 그래서 영상에서는 사진 속 점들이
어디로 움직였는지만 재고, 화면에는 언제나 내가 찍은 사진의 화소를 쓴다.
  1) 사진의 특징점이 영상 프레임마다 어디에 있는지 찾는다 (밝기·색이 바뀌어도 되게 무늬만 본다)
  2) 영상 끝에서 점마다 얼마나 옮겨 갔는지를 뻣뻣한 판 하나로 잇는다 (가까운 곳과 먼 곳이 다르게 움직인다)
  3) 물건이 휘거나 접히지 않는지 확인한다. 하나라도 못 미더우면 쓰지 않는다 (엔진의 확대·이동으로 대신한다)
움직임이 식으로 남으므로 길이·프레임 수·화면비가 달라도 다시 만들 필요가 없다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

GRID_W = 24                            # 움직임 지도의 가로 칸 수
STIFF = 0.02                           # 판이 뻣뻣한 정도
WORK = 640                             # 움직임을 재는 크기 (긴 쪽 화소)
SMALL, LARGE = 0.030, 0.075            # 끝까지 갔을 때 화소가 움직이는 크기 (사진 폭 비율): 이 사이로 맞춘다


@dataclass
class Motion:
    """사진의 점 p(0~1)가 진행도 u 에서 p + u·go 로 간다 (일정한 속도, 0 = 사진 그대로). 거리는 사진 폭·높이에 대한 비율."""
    go: np.ndarray                     # (칸 높이, 칸 너비, 2). 첫 칸 = 사진의 왼쪽 위 끝, 마지막 칸 = 오른쪽 아래 끝
    camera: str = "in"                 # 이 움직임을 만들 때 시킨 카메라
    info: dict = field(default_factory=dict)

    def reach(self, seconds: float) -> float:
        """컷이 짧으면 움직임도 짧게: 1초에 화면 폭의 2% 쯤 움직이도록 진행도를 어디까지 쓸지 (0.35~1)."""
        size = float(np.percentile(np.linalg.norm(self.go, axis=2), 90))
        return float(np.clip(0.02 * seconds / max(1e-6, size), 0.35, 1.0))

    def turns(self, u: np.ndarray, seconds: float, reverse: bool = False) -> np.ndarray:
        """프레임마다의 진행도. 다가가기는 사진 그대로에서 시작하고, 옆이나 위로 가는 움직임은 사진 그대로가 한가운데 온다
        (양쪽으로 반씩 움직여야 사진 바깥이 덜 드러나고, 덜 확대해도 된다)."""
        return ((1 - u if reverse else u) - (0.0 if self.camera in ("in", "out") else 0.5)) * self.reach(seconds)

    def margin(self, turns: np.ndarray) -> float:
        """그만큼 움직이는 동안 사진 바깥이 보이지 않으려면 얼마나 확대해야 하나 (1.0 = 그대로)."""
        z = 1.0
        for u in np.linspace(float(turns.min()), float(turns.max()), 9):
            b = self.back(float(u))
            gh, gw = b.shape[:2]
            for side in (-b[0, :, 1], -b[:, 0, 0], b[-1, :, 1], b[:, -1, 0]):       # 테두리에서 사진 밖을 가리키는 만큼
                z = max(z, 1 / (1 - 2 * float(np.clip(side.max(), 0, 0.2))))
        return z

    def draw(self, img: np.ndarray, M: np.ndarray, size: tuple[int, int], u: float) -> np.ndarray:
        """사진을 u 만큼 움직인 다음 행렬 M(사진 화소 → 화면 화소)으로 그린다. 두 변환을 합쳐 한 번만 하므로 또렷하다."""
        h, w = img.shape[:2]
        b = self.back(u)
        gh, gw = b.shape[:2]
        n = 4                                              # 칸 사이를 매끈하게 (4배 촘촘히)
        yy, xx = np.mgrid[0:(gh - 1) * n + 1, 0:(gw - 1) * n + 1].astype(np.float32) / n
        b = cv2.remap(b, xx, yy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE) * np.float32([w, h])
        S = np.float64([[(w - 1) / ((gw - 1) * n), 0, 0], [0, (h - 1) / ((gh - 1) * n), 0], [0, 0, 1]])
        off = cv2.warpAffine(b, (np.vstack([M, [0, 0, 1]]) @ S)[:2], size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        I = cv2.invertAffineTransform(np.float64(M))
        x, y = np.arange(size[0], dtype=np.float32), np.arange(size[1], dtype=np.float32)[:, None]
        X = off[..., 0] + np.float32(I[0, 0]) * x + np.float32(I[0, 1]) * y + np.float32(I[0, 2])
        Y = off[..., 1] + np.float32(I[1, 0]) * x + np.float32(I[1, 1]) * y + np.float32(I[1, 2])
        return cv2.remap(img, X, Y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    def save(self, f) -> None:
        with open(f, "wb") as h:
            np.savez_compressed(h, go=self.go.astype(np.float32), camera=self.camera)

    @staticmethod
    def load(f) -> "Motion":
        with np.load(f, allow_pickle=False) as d:
            return Motion(d["go"], str(d["camera"]))

    def back(self, u: float) -> np.ndarray:
        """거꾸로: 움직인 화면의 점 q 에 원본의 어느 점이 와 있나 (q + back = p)."""
        d = self.go * np.float32(u)
        gh, gw = d.shape[:2]
        yy, xx = np.mgrid[0:gh, 0:gw].astype(np.float32)
        b = -d
        for _ in range(5):
            b = -cv2.remap(d, xx + b[..., 0] * (gw - 1), yy + b[..., 1] * (gh - 1), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return b


def _pattern(img: np.ndarray) -> np.ndarray:
    """밝기와 색을 지우고 무늬만 남긴 회색 그림 (AI 가 색을 바꿔도 같은 점을 찾게)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    s = max(img.shape[:2]) / 60
    m = cv2.GaussianBlur(g, (0, 0), s)
    d = np.sqrt(cv2.GaussianBlur((g - m) ** 2, (0, 0), s)) + 5
    return np.clip((g - m) / d * 44 + 128, 0, 255).astype(np.uint8)


def track(photo: np.ndarray, frames: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """특징점의 (처음 자리 (N,2), 프레임별 자리 (T,N,2), 믿을 수 있는지 (T,N)). 단위는 화소."""
    h, w = frames[0].shape[:2]
    p0 = _pattern(cv2.resize(photo, (w, h), interpolation=cv2.INTER_AREA))
    pts = cv2.goodFeaturesToTrack(p0, 3000, 0.004, max(4.0, w / 80), blockSize=5)
    if pts is None:
        return np.zeros((0, 2)), np.zeros((len(frames), 0, 2)), np.zeros((len(frames), 0), bool)
    lk = dict(winSize=(21, 21), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01), flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    now, where, ok = pts.copy(), [], []
    for f in frames:                                       # 늘 처음 사진과 견주므로 오차가 쌓이지 않는다
        g = _pattern(f)
        q, s1, _ = cv2.calcOpticalFlowPyrLK(p0, g, pts, now.copy(), **lk)
        r, s2, _ = cv2.calcOpticalFlowPyrLK(g, p0, q, pts.copy(), **lk)
        good = (s1[:, 0] > 0) & (s2[:, 0] > 0) & (np.linalg.norm(r - pts, axis=2)[:, 0] < 0.6)
        now = np.where(good[:, None, None], q, now)
        where.append(q[:, 0])
        ok.append(good)
    return pts[:, 0].astype(np.float64), np.stack(where).astype(np.float64), np.stack(ok)


def _until(p: np.ndarray, q: np.ndarray, ok: np.ndarray, w: int) -> int:
    """앞에서부터 몇 장까지 쓸 수 있나. 화면이 무너져 점을 잃기 시작하거나, 이미 충분히 움직였으면 거기서 멈춘다."""
    alive = ok.mean(axis=1)                                # AI 가 잔무늬를 새로 그리므로 좋은 영상에서도 20~30% 만 남는다
    enough, last = max(0.12, 0.5 * float(np.median(alive[3:8]))), 0
    for k in range(len(q)):
        if alive[k] < enough:
            break
        last = k
        if k >= 7 and float(np.percentile(np.linalg.norm(q[k][ok[k]] - p[ok[k]], axis=1), 90)) >= LARGE * w:
            break
    return last + 1


def _ends(p: np.ndarray, q: np.ndarray, ok: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """점마다 (쓸 수 있는 데까지의) 영상 끝에서 얼마나 옮겨 가 있나. (이동량 (N,2) 화소, 그 사이의 떨림 (N,) 화소. 못 본 점은 떨림이 무한대)"""
    n = max(3, len(q) // 4)
    d = np.where(ok[-n:, :, None], q[-n:] - p[None], np.nan)
    seen = ok[-n:].sum(axis=0) >= max(2, n // 2)
    D, e = np.zeros((len(p), 2)), np.full(len(p), np.inf)
    if seen.any():
        D[seen] = np.nanmedian(d[:, seen], axis=0)
        t = np.arange(n) - (n - 1) / 2                     # 카메라가 계속 가고 있어도 되게 일정한 이동은 뺀다
        v = np.nansum(t[:, None, None] * (d[:, seen] - D[seen]), axis=0) / float((t ** 2).sum())
        e[seen] = np.nanmedian(np.linalg.norm(d[:, seen] - D[seen] - t[:, None, None] * v, axis=2), axis=0)
    return D, e


def _plate(p: np.ndarray, c: np.ndarray, w0: np.ndarray, gw: int, gh: int) -> tuple[np.ndarray, np.ndarray]:
    """점들의 움직임을 지나는 '얇은 판'. 판이 뻣뻣해서 좁은 곳만 따로 휘지 않는다 (물건의 곧은 선이 곧게 남는다).
    따로 노는 점(반사·잘못 찾은 점)은 되풀이하며 무시한다. (칸마다 값 (gh·gw, K), 점마다 남은 차이 (N, K))"""
    x, y = p[:, 0] * (gw - 1), p[:, 1] * (gh - 1)
    i, j = np.clip(x.astype(int), 0, gw - 2), np.clip(y.astype(int), 0, gh - 2)
    fx, fy = x - i, y - j
    P, n = np.zeros((len(p), gw * gh)), np.arange(len(p))
    for di, dj, v in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)), (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
        P[n, (j + dj) * gw + i + di] += v
    I = np.arange(gw * gh).reshape(gh, gw)
    bend = []                                              # 휘어짐: 가로·세로 두 번 미분, 비틀림
    for cells, v in (((I[:, :-2], I[:, 1:-1], I[:, 2:]), (1, -2, 1)), ((I[:-2], I[1:-1], I[2:]), (1, -2, 1)),
                     ((I[:-1, :-1], I[:-1, 1:], I[1:, :-1], I[1:, 1:]), (2 ** .5, -(2 ** .5), -(2 ** .5), 2 ** .5))):
        R = np.zeros((cells[0].size, gw * gh))
        for q, t in zip(cells, v):
            R[np.arange(q.size), q.ravel()] = t
        bend.append(R.T @ R)
    B = sum(bend) * STIFF * w0.sum() + np.eye(gw * gh) * 1e-9
    w = w0.copy()
    for _ in range(10):
        A = P * w[:, None]
        g = np.linalg.solve(A.T @ P + B, A.T @ c)
        r = c - P @ g
        m = np.linalg.norm(r, axis=1)
        s = max(0.0008, 1.5 * float(np.median(m)))
        w = w0 / (1 + (m / s) ** 2) ** 2
    return g, r


def learn(photo: np.ndarray, frames: list[np.ndarray]) -> Motion | None:
    """사진과 (그 사진에서 시작한) 영상 프레임들 → 움직임. 못 미더우면 None 이고, 이유는 why() 로 본다."""
    k = min(1.0, WORK / max(frames[0].shape[:2]))
    if k < 1:                                              # 작게 줄여서 재는 편이 빠르고, 흐린 무늬도 잘 찾는다
        frames = [cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) for f in frames]
    h, w = frames[0].shape[:2]
    p, q, ok = track(photo, frames)
    if len(p) < 40:
        return _no("움직임을 잴 무늬가 모자랍니다", 점=len(p))
    use = _until(p, q, ok, w)
    if use < 6:
        return _no("영상이 처음부터 사진과 달라졌습니다", 쓸만한=f"{use}장")
    c, err = _ends(p, q[:use], ok[:use])
    good = err < max(1.2, 0.004 * w)
    if good.sum() < 40:
        return _no("영상 끝에서 사진의 점들을 다시 찾지 못했습니다", 점=int(good.sum()))
    p, c, err = p[good] / (w, h), c[good] / (w, h), err[good]      # 여기부터 0~1
    gw, gh = GRID_W, max(8, int(round(GRID_W * h / w)))
    g, rest = _plate(p, c, 1 / (1 + (err / 0.8) ** 2), gw, gh)
    off = np.linalg.norm(rest, axis=1)
    cells = np.unique((p[:, 0] * 5.999).astype(int) + 6 * (p[:, 1] * 9.999).astype(int))
    m = Motion(g.reshape(gh, gw, 2).astype(np.float32),
               info={"frames": use, "points": len(p), "seen": round(len(cells) / 60, 2), "agree": round(float((off < 0.006).mean()), 2)})
    return _check(m)


def _check(m: Motion) -> Motion | None:
    """크기를 알맞게 맞추고, 접히거나 휘는지 확인한다."""
    size = float(np.percentile(np.linalg.norm(m.go, axis=2), 90))
    if size < 0.010:
        return _no("영상 속 카메라가 거의 움직이지 않았습니다", 움직임=f"{size * 100:.1f}%")
    if m.info["seen"] < 0.35:
        return _no("움직임을 잴 무늬가 모자랍니다", 잰곳=f"{m.info['seen'] * 100:.0f}%")
    if m.info["agree"] < 0.55:
        return _no("사진 속 물건들이 제각각 움직였습니다", 일치=f"{m.info['agree'] * 100:.0f}%")
    m.go *= np.float32(np.clip(1.0, min(2.5, SMALL / size), LARGE / size))
    gh, gw = m.go.shape[:2]
    (uy, ux), (vy, vx) = ([np.gradient(m.go[..., k], axis=a) * n for a, n in ((0, gh - 1), (1, gw - 1))] for k in (0, 1))
    det = (1 + ux) * (1 + vy) - uy * vx
    if float(det.min()) < 0.6 or float(det.max()) > 1.7:
        return _no("화면이 접히거나 늘어나 보입니다", 최소=f"{det.min():.2f}", 최대=f"{det.max():.2f}")
    m.info.update(size=round(float(np.percentile(np.linalg.norm(m.go, axis=2), 90)), 4), before=round(size, 4),
                  stretch=(round(float(det.min()), 2), round(float(det.max()), 2)))
    return m


_why = ""


def why() -> str:
    """마지막 learn() 이 None 을 준 이유."""
    return _why


def _no(text: str, **info) -> None:
    global _why
    _why = text + (f" ({', '.join(f'{k} {v}' for k, v in info.items())})" if info else "")
