"""종이 사진 알아보기: 앨범을 폰으로 찍은 사진과 네컷 사진.

- 앨범 사진: 여백(앨범 종이)을 잘라 내고 비스듬히 찍힌 것을 반듯하게 편다. 색은 건드리지 않는다.
- 네컷 사진: 한 파일에 든 여러 장을 칸마다 나눈다.
- 옆으로 누운 사진: 얼굴 방향을 보고 어느 쪽으로 돌려야 하는지 알려 준다.
일반 사진을 잘못 자르지 않는 것이 먼저라, 조금이라도 애매하면 손대지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from . import vision

ROTATE = (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)      # 시계 방향 90도 횟수


def _shrink(bgr: np.ndarray, long_side: int) -> tuple[np.ndarray, float]:
    k = min(1.0, long_side / max(bgr.shape[:2]))
    return (cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else bgr), k


# ---------------------------------------------------------------- 바로 세우기

def facing(bgr: np.ndarray) -> list[float]:
    """시계 방향으로 0·90·180·270도 돌렸을 때 얼굴이 얼마나 바로 서 보이는지.

    검출기는 누운 얼굴도 찾아내지만 진짜 방향일 때 점수가 가장 높다. 그래서 점수 차이를 크게 쳐서 견준다."""
    det = vision.yunet_detector()
    if det is None:
        return [0.0] * 4
    small, _ = _shrink(bgr, 640)
    got = []
    for how in ROTATE:
        im = small if how is None else cv2.rotate(small, how)
        h, w = im.shape[:2]
        det.setInputSize((w, h))
        _, faces = det.detect(im)
        v = 0.0
        for f in faces if faces is not None else []:
            dx, dy = (f[10:12] + f[12:14]) / 2 - (f[4:6] + f[6:8]) / 2       # 눈 → 입
            if f[3] / h >= 0.03 and dy > 0 and abs(dx) < 0.7 * dy:
                v += max(0.0, float(f[-1]) - 0.6) ** 2
        got.append(v)
    return got


def turn_from(scores: list[float]) -> int:
    """바로 세우려면 시계 방향으로 90도씩 몇 번 돌려야 하나 (0 = 똑바르거나 확실하지 않음)."""
    k = int(np.argmax(scores))
    return k if k and scores[k] >= 0.05 and scores[k] >= 1.8 * max(v for i, v in enumerate(scores) if i != k) else 0


# ---------------------------------------------------------------- 네컷 사진

def _borders(im: np.ndarray, axis: int) -> np.ndarray:
    """편집으로 붙인 그림의 경계처럼 딱 한 줄에서 색이 바뀌고 양쪽 색이 다른 화소 (axis 1 = 세로선, 0 = 가로선)."""
    f = im.astype(np.float32)
    flat = (lambda k: k[None, :]) if axis == 1 else (lambda k: k[:, None])
    d = np.abs(np.diff(f, axis=axis)).max(axis=2)
    d = np.pad(d, ((0, 0), (1, 0)) if axis == 1 else ((1, 0), (0, 0)))
    near = cv2.filter2D(d, -1, flat(np.float32([1, 1, 1, 1, 0, 0, 0, 1, 1, 1, 1]) / 8), borderType=cv2.BORDER_REFLECT)
    step = np.abs(cv2.filter2D(f, -1, flat(np.float32([-1, -1, -1, 0, 0, 1, 1, 1]) / 3), borderType=cv2.BORDER_REFLECT)).max(axis=2)
    hit = ((d >= 5) & (d > 2 * near) & (step >= 5)).astype(np.float32)      # 잎사귀 무늬는 옆 줄도 같이 바뀌고, 얇은 줄은 양쪽 색이 같다
    return cv2.dilate(hit, np.ones((1, 3) if axis == 1 else (3, 1), np.uint8))


def _peaks(p: np.ndarray, least: float, most: int) -> list[int]:
    got: list[int] = []
    for i in np.argsort(-p):
        if p[i] < least or len(got) >= most:
            break
        if all(abs(i - j) > 4 for j in got):
            got.append(int(i))
    return sorted(got)


def panels(bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """네컷 사진의 칸들 [(왼쪽, 위, 오른쪽, 아래)] 화소. 크기가 같은 칸이 틈을 두고 셋 이상 줄 맞춰 있을 때만."""
    im, k = _shrink(bgr, 1200)
    h, w = im.shape[:2]
    if min(h, w) < 160:
        return []
    ver, hor = _borders(im, 1), _borders(im, 0)
    cv = np.vstack([np.zeros((1, w)), np.cumsum(ver, axis=0)])
    ch = np.hstack([np.zeros((h, 1)), np.cumsum(hor, axis=1)])
    xs, ys = _peaks(ver.mean(axis=0), 0.22, 14), _peaks(hor.mean(axis=1), 0.30, 22)
    boxes = []
    for i, x0 in enumerate(xs):
        for x1 in xs[i + 1:]:
            if x1 - x0 < 0.25 * w:
                continue
            top = {y: (ch[y, x1] - ch[y, x0]) / (x1 - x0) for y in ys}
            for a, y0 in enumerate(ys):
                for y1 in ys[a + 1:] if top[y0] >= 0.45 else []:
                    if top[y1] < 0.45 or y1 - y0 < 0.10 * h or not 0.4 < (x1 - x0) / (y1 - y0) < 2.6:
                        continue
                    left, right = ((cv[y1, x] - cv[y0, x]) / (y1 - y0) for x in (x0, x1))
                    sure = (top[y0] + top[y1] + left + right) / 4
                    if min(left, right) >= 0.45 and sure >= 0.68:
                        boxes.append((x0, y0, x1, y1, sure))
    best, score = [], 0.0
    for q in boxes:
        same = [r for r in boxes if abs(r[2] - r[0] - q[2] + q[0]) <= 4 and abs(r[3] - r[1] - q[3] + q[1]) <= 4]
        got: list = []
        for r in sorted(same, key=lambda r: -r[4]):
            if all(min(r[2], o[2]) - max(r[0], o[0]) <= -3 or min(r[3], o[3]) - max(r[1], o[1]) <= -3 for o in got):   # 칸 사이에는 틈이 있다
                got.append(r)
        area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in got) / (w * h)
        v = area * (sum(r[4] for r in got) / max(1, len(got))) ** 8
        if len(got) >= 3 and area >= 0.45 and v > score:
            best, score = got, v
    best.sort(key=lambda r: (round(r[1] / (0.05 * h)), r[0]))
    return [_snap(bgr, tuple(v / k for v in r[:4]), int(2 / k) + 2) for r in best]


def _snap(bgr: np.ndarray, box: tuple, reach: int) -> tuple[int, int, int, int]:
    """원본 크기에서 경계를 한 화소까지 맞추고, 테두리가 비치지 않게 두 화소 안쪽으로."""
    h, w = bgr.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box)

    def edge(at: int, axis: int) -> int:
        a, b = max(1, at - reach), min((w if axis == 1 else h) - 1, at + reach + 1)
        part = bgr[y0 + 4:y1 - 4, a - 1:b] if axis == 1 else bgr[a - 1:b, x0 + 4:x1 - 4]
        d = np.abs(np.diff(part.astype(np.int16), axis=axis)).max(axis=2)
        p = np.minimum(d, 40).mean(axis=1 - axis)
        return a + int(np.argmax(p)) if p.size else at

    return edge(x0, 1) + 2, edge(y0, 0) + 2, edge(x1, 1) - 2, edge(y1, 0) - 2


# ---------------------------------------------------------------- 앨범 사진

LONG = 480                                       # 변을 찾을 때의 크기
SLOPES = np.linspace(-0.10, 0.10, 35)            # 6도쯤 비스듬한 것까지
SURE = 0.85                                      # 마주 보는 두 변이 이만큼 또렷해야 앨범이다 (재 보니 앨범은 0.94 이상, 개집 문·주유기는 0.8 이하)


def _lines(im: np.ndarray, partly: bool) -> list[tuple[float, float, float]]:
    """왼쪽 변 후보 [(얼마나 이어졌나, x, 기울기)], x = 가운데 높이에서의 자리. partly = 모서리만 살짝 보이는 변도."""
    h, w = im.shape[:2]
    k = np.float32([[-1, -1, -1, 0, 1, 1, 1]]) / 3
    hit = np.clip(np.abs(cv2.filter2D(im.astype(np.float32), -1, k, borderType=cv2.BORDER_REPLICATE)).max(axis=2) / 14.0, 0, 1)
    hit[:, :2] = 0
    pad = int(0.06 * w)
    m = pad + int(0.42 * w)
    one = np.ones((h, w), np.float32)
    out = []
    for b in SLOPES:
        M = np.float32([[1, -b, b * h / 2 + pad], [0, 1, 0]])                # 기운 변이 똑바로 서도록 민다
        n = cv2.warpAffine(one, M, (m, h), flags=cv2.INTER_LINEAR).sum(axis=0)
        p = cv2.warpAffine(hit, M, (m, h), flags=cv2.INTER_LINEAR).sum(axis=0) / np.maximum(n, (0.22 if partly else 0.93) * h)
        out += [(float(p[x]), float(x - pad), float(b)) for x in np.argsort(-p)[:6]]
    return sorted(out, reverse=True)


def _paper(im: np.ndarray, x: float, b: float) -> tuple[float, np.ndarray]:
    """변 바로 바깥이 앨범 종이처럼 밝고 옅고 고른 줄의 비율과 그 종이의 색(Lab)."""
    h, w = im.shape[:2]
    e = x + b * (np.arange(h) - h / 2)
    rows = np.flatnonzero((e >= 4) & (e < w - 6))
    if len(rows) < 0.2 * h:
        return 0.0, np.zeros(3)
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2Lab).astype(np.float32)
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    r = []
    for y in rows:
        a = max(0, int(e[y] - 9))
        z = max(a + 1, int(e[y] - 2))
        r.append((*lab[y, a:z].mean(axis=0), hsv[y, a:z, 1].mean(), hsv[y, a:z, 2].mean()))
    r = np.array(r)
    color = np.median(r[:, :3], axis=0)
    return float(((_apart(r[:, :3], color) < 9) & (r[:, 3] < 75) & (r[:, 4] > 125)).mean()), color


def _apart(lab: np.ndarray, color: np.ndarray) -> np.ndarray:
    """색 차이. 그늘 때문에 밝기는 쉽게 달라지므로 반만 친다."""
    return np.sqrt((((lab - color) * [0.5, 1, 1]) ** 2).sum(axis=-1))


def _sides(im: np.ndarray, partly: bool = False) -> list[tuple | None]:
    """왼·위·오른·아래 변 (점수, x, 기울기, 종이색, 종이다움). 못 찾으면 None. 네 변 모두 '왼쪽 변'이 되도록 돌려 놓고 찾는다."""
    out = []
    for turn in (0, 3, 2, 1):
        q = im if turn == 0 else cv2.rotate(im, ROTATE[turn])
        best, tried = None, []
        for sure, x, b in _lines(q, partly):
            if sure < 0.55 or len(tried) >= 14:
                break
            if any(abs(x - x2) < 3 and abs(b - b2) < 0.02 for x2, b2 in tried):
                continue
            tried.append((x, b))
            p, color = _paper(q, x, b)
            if p >= 0.72 and (best is None or sure * p > best[0]):
                best = (sure * p, x, b, color, p)
        out.append(best)
    return out


def _fit(bgr: np.ndarray, i: int, x: float, b: float, k: float) -> tuple[float, float]:
    """작은 그림에서 찾은 변을 큰 그림에서 다시 맞춘다. 돌려놓은 그림에서 (가운데 높이의 자리, 기울기)."""
    q = bgr if i == 0 else cv2.rotate(bgr, ROTATE[(0, 3, 2, 1)[i]])
    h, w = q.shape[:2]
    x, reach = x / k, int(3 / k) + 2
    ys, at = [], []
    for y in np.linspace(2, h - 3, 160).astype(int):
        c = x + b * (y - h / 2)
        a, z = int(c - reach), int(c + reach)
        if a < 4 or z > w - 4:
            continue
        r = q[max(0, y - 1): y + 2, a - 3:z + 3].astype(np.float32).mean(axis=0)
        s = np.abs(np.stack([r[j + 3:j + 6].mean(axis=0) - r[j:j + 3].mean(axis=0) for j in range(z - a)])).max(axis=1)
        if s.max() >= 8:
            ys.append(y - h / 2)
            at.append(a + int(np.argmax(s)))
    if len(ys) < 30:
        return x, b
    ys, at = np.array(ys, float), np.array(at, float)
    keep = np.ones(len(ys), bool)
    for _ in range(6):                                                       # 튀는 줄을 빼 가며 곧은 선을 맞춘다
        b1, x1 = np.polyfit(ys[keep], at[keep], 1)
        off = np.abs(at - (x1 + b1 * ys))
        now = off <= max(1.5, 2.0 * float(np.median(off[keep])))
        if now.sum() < 20 or (now == keep).all():
            break
        keep = now
    return (float(x1), float(b1)) if abs(x1 - x) < 2 * reach and abs(b1 - b) < 0.03 else (x, b)


def _quad(sides: list[tuple[float, float] | None], w: int, h: int) -> np.ndarray:
    """변 네 개(왼·위·오른·아래, 없으면 그림 끝)가 만나는 네 모서리."""
    back = [lambda x, y: (x, y), lambda x, y: (w - y, x), lambda x, y: (w - x, h - y), lambda x, y: (y, h - x)]
    line = []
    for i, g in enumerate(sides):
        n = h if i % 2 == 0 else w
        x, b = g or (0.0, 0.0)
        line.append([back[i](x - b * n / 2, 0.0), back[i](x + b * n / 2, float(n))])

    def meet(a, b):
        (x1, y1), (x2, y2) = a
        (x3, y3), (x4, y4) = b
        d = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        p, q = x1 * y2 - y1 * x2, x3 * y4 - y3 * x4
        return (p * (x3 - x4) - (x1 - x2) * q) / d, (p * (y3 - y4) - (y1 - y2) * q) / d

    return np.float32([meet(line[0], line[1]), meet(line[2], line[1]), meet(line[2], line[3]), meet(line[0], line[3])])


def _clear(im: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    """모서리 a 에서 b 까지 경계가 얼마나 또렷하게 이어지나 (0~1). 여백을 넉넉히 두고 찍었으면 변이 화면보다 짧다."""
    h, w = im.shape[:2]
    up = abs(b[1] - a[1]) > abs(b[0] - a[0])
    k = np.float32([[-1, -1, -1, 0, 1, 1, 1]]) / 3
    hit = np.clip(np.abs(cv2.filter2D(im.astype(np.float32), -1, k if up else k.T, borderType=cv2.BORDER_REPLICATE)).max(axis=2) / 14.0, 0, 1)
    hit = cv2.dilate(hit, np.ones((1, 3) if up else (3, 1), np.uint8))
    p = np.round(a + (b - a) * np.linspace(0.01, 0.99, max(20, int(np.abs(b - a).max())))[:, None]).astype(int)
    p = p[(p[:, 0] >= 0) & (p[:, 0] < w) & (p[:, 1] >= 0) & (p[:, 1] < h)]
    return float(hit[p[:, 1], p[:, 0]].mean()) if len(p) > 10 else 0.0


def corners(bgr: np.ndarray, near_album: bool = False) -> np.ndarray | None:
    """앨범에 붙은 사진의 네 모서리(왼위·오른위·오른아래·왼아래). 앨범을 찍은 사진이 아니면 None.
    near_album = 같이 준 사진 가운데 앨범 사진이 여럿이면 기준을 낮춘다."""
    im, k = _shrink(bgr, LONG)
    if min(im.shape[:2]) < 120:
        return None
    got = _sides(im)
    if sum(g is not None for g in got) < 2:
        return None
    if not near_album:                                                       # 마주 보는 두 변이 또렷해야 한다
        q = _quad([g and g[1:3] for g in got], im.shape[1], im.shape[0])
        score = [g[4] * _clear(im, q[i], q[j]) if g else 0.0 for g, (i, j) in zip(got, ((0, 3), (0, 1), (1, 2), (3, 2)))]
        if max(min(score[0], score[2]), min(score[1], score[3])) < SURE:
            return None
    papers = [g[3] for g in got if g]
    if max(c[0] for c in papers) - min(c[0] for c in papers) > 60:           # 한 앨범의 종이라고 보기 어렵다
        return None
    if None in got:                                                          # 앨범인 것이 분명하면 살짝만 보이는 변도 찾는다
        got = [g or m for g, m in zip(got, _sides(im, True))]
        lab = cv2.cvtColor(im, cv2.COLOR_BGR2Lab).astype(np.float32)
        n = max(3, int(0.03 * min(im.shape[:2])))
        for g, rim in zip(got, (lab[:, :n], lab[:n], lab[:, -n:], lab[-n:])):
            same = np.min([_apart(rim.reshape(-1, 3), c) for c in papers], axis=0) < 12
            if g is None and not near_album and same.mean() > 0.5:           # 끝까지 종이색 = 흰 배경에 놓인 물건
                return None
    h, w = bgr.shape[:2]
    inside = 0.004 * max(h, w)                                               # 가장자리 그늘이 남지 않게 조금 안쪽으로
    fine = [g and _fit(bgr, i, g[1], g[2], k) for i, g in enumerate(got)]
    quad = _quad([g and (g[0] + inside, g[1]) for g in fine], w, h)
    return quad if cv2.contourArea(quad) >= 0.4 * h * w else None


def flatten(bgr: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """네 모서리를 반듯한 네모로 편다. 모서리가 찍히지 않아 원본에 없는 부분은 잘라 낸다."""
    side = lambda a, b: float(np.linalg.norm(quad[a] - quad[b]))  # noqa: E731
    w, h = int(round((side(0, 1) + side(3, 2)) / 2)), int(round((side(0, 3) + side(1, 2)) / 2))
    M = cv2.getPerspectiveTransform(quad, np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
    out = cv2.warpPerspective(bgr, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    there = cv2.warpPerspective(np.full(bgr.shape[:2], 255, np.uint8), M, (w, h), flags=cv2.INTER_NEAREST)
    x0, y0, x1, y1 = 0, 0, w, h
    step = max(1, int(0.004 * max(w, h)))
    while x1 - x0 > w // 2 and y1 - y0 > h // 2:
        gone = [(there[y0:y1, x0] == 0).mean(), (there[y0, x0:x1] == 0).mean(), (there[y0:y1, x1 - 1] == 0).mean(), (there[y1 - 1, x0:x1] == 0).mean()]
        i = int(np.argmax(gone))
        if gone[i] == 0:
            break
        x0, y0, x1, y1 = x0 + step * (i == 0), y0 + step * (i == 1), x1 - step * (i == 2), y1 - step * (i == 3)
    return out[y0:y1, x0:x1]


# ---------------------------------------------------------------- 한꺼번에

@dataclass
class Sheet:
    """사진 한 장을 미리 훑어 알아낸 것."""
    size: tuple[int, int]
    boxes: list[tuple[int, int, int, int]] = field(default_factory=list)      # 네컷 사진의 칸들
    quad: np.ndarray | None = None                                            # 앨범 속 사진의 네 모서리
    framed: bool = False                                                      # 종이가 아니라 편집으로 넣은 단색 테두리 (옛 사진이 아니다)
    facing: list[float] = field(default_factory=lambda: [0.0] * 4)


def look(bgr: np.ndarray, near_album: bool = False) -> Sheet:
    s = Sheet((bgr.shape[1], bgr.shape[0]), panels(bgr))
    if not s.boxes:
        s.quad = corners(bgr, near_album)
        s.framed = s.quad is not None and _plain_border(bgr, s.quad)
        s.facing = facing(bgr if s.quad is None else flatten(bgr, s.quad))
    return s


def _plain_border(bgr: np.ndarray, quad: np.ndarray) -> bool:
    """바깥이 편집으로 채운 한 가지 색인지. 앨범을 찍었으면 종이에 그늘과 잡티가 있어 밝기가 고르지 않다."""
    im, k = _shrink(bgr, LONG)
    out = np.full(im.shape[:2], 255, np.uint8)
    c = quad.mean(axis=0)
    cv2.fillConvexPoly(out, np.int32(np.round((c + (quad - c) * 1.03) * k)), 0)
    v = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)[out > 0].astype(np.float32)
    return len(v) > 50 and float(np.percentile(v, 90) - np.percentile(v, 10)) < 3.0


def settle(sheets: dict[int, Sheet]) -> tuple[dict[int, int], set[int], dict[int, int]]:
    """({바로 세울 사진: 돌릴 횟수}, 앨범 사진들, {누운 것 같지만 확실하지 않은 사진: 돌릴 횟수}).

    누워 있는 아기를 찍은 보통 사진을 돌려 버리면 안 되므로, 저절로 돌리는 것은 앨범을 찍은 사진뿐이다.
    앨범은 한자리에서 이어 찍기 때문에, 애매한 장은 같이 찍은 다른 장들의 방향을 따른다."""
    album = {i for i, s in sheets.items() if s.quad is not None and not s.framed}
    sure = {i: turn_from(s.facing) for i, s in sheets.items()}
    votes = [sure[i] for i in album if sure[i]]
    most = max(set(votes), key=votes.count) if len(votes) >= 2 else 0
    sizes = [sheets[i].size for i in album if sure[i] == most]
    turn, maybe = {}, {}
    for i, s in sheets.items():
        k = sure[i]
        if i not in album and k and k == most and sizes.count(s.size) >= 2:   # 여백 없이 꽉 차게 찍은 앨범 사진
            album.add(i)
        if i in album:
            k = k or (most if most and int(np.argmax(s.facing)) == most and s.facing[most] >= 0.02 else 0)
            if k:
                turn[i] = k
        elif k:
            maybe[i] = k
    return turn, album, maybe
