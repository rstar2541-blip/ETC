"""소재를 편집자의 눈으로 보기: 프레임마다 흔들림·패닝·초점·피사체 움직임·얼굴·중요한 영역을 잰다.

여기서 나온 값으로
  - 어느 구간을 쓸지 (흔들리거나 딴 데를 찍은 부분은 버림)
  - 카메라를 어떻게 안정시키고 어디를 보여 줄지
  - 자막을 어디에 놓아야 얼굴·제품을 가리지 않는지
를 정한다. 모든 위치는 0~1 (가로·세로 비율) 좌표다.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .ff import FrameReader, VideoInfo, parallel

GRID = 24          # 중요도 지도 칸 수 (GRID×GRID)
LONG = 384         # 분석용 긴 변 크기


# ---------------------------------------------------------------- 공통 도우미

def gaussian_smooth(a: np.ndarray, sigma: float) -> np.ndarray:
    """1차원(또는 열마다) 가우시안 평활화. 양 끝은 값 유지."""
    a = np.asarray(a, np.float64)
    if sigma <= 0 or len(a) < 3:
        return a.copy()
    r = max(1, int(round(sigma * 3)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    if a.ndim == 1:
        return np.convolve(np.pad(a, r, mode="edge"), k, mode="valid")
    return np.stack([np.convolve(np.pad(a[:, j], r, mode="edge"), k, mode="valid") for j in range(a.shape[1])], axis=1)


def median_smooth(a: np.ndarray, k: int) -> np.ndarray:
    a = np.asarray(a, np.float64)
    if k < 3 or len(a) < 3:
        return a.copy()
    r = k // 2
    p = np.pad(a, r, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(p, 2 * r + 1), axis=-1)


def analysis_size(w: int, h: int, long_side: int = LONG) -> tuple[int, int]:
    s = min(1.0, long_side / max(w, h))
    return max(16, int(round(w * s / 2)) * 2), max(16, int(round(h * s / 2)) * 2)


# ---------------------------------------------------------------- 얼굴

MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
YUNET_FILE = "face_detection_yunet_2023mar.onnx"
YUNET_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")
_local = threading.local()      # 검출기는 입력 크기를 바꿔 가며 쓰므로 스레드마다 따로 둔다
_model_lock = threading.Lock()
_model_state: dict = {"path": None, "failed": False}


def _yunet_model() -> Path | None:
    with _model_lock:
        if _model_state["path"] or _model_state["failed"]:
            return _model_state["path"]
        try:
            import shutil
            import urllib.request

            path = MODEL_DIR / YUNET_FILE
            if not path.exists():
                MODEL_DIR.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".part")
                with urllib.request.urlopen(YUNET_URL, timeout=30) as r, open(tmp, "wb") as f:
                    shutil.copyfileobj(r, f)
                if tmp.stat().st_size < 100_000:  # LFS 포인터 등 잘못 받은 경우
                    tmp.unlink(missing_ok=True)
                    raise OSError("얼굴 모델을 받지 못함")
                tmp.replace(path)
            _model_state["path"] = path
        except Exception:
            _model_state["failed"] = True
        return _model_state["path"]


def yunet_detector():
    """OpenCV YuNet 얼굴 검출기 (처음 한 번 230KB 모델을 내려받음). 실패하면 None."""
    det = getattr(_local, "det", None)
    if det is None:
        det = False
        path = _yunet_model()
        if path is not None:
            try:
                det = cv2.FaceDetectorYN.create(str(path), "", (320, 320), 0.6, 0.3, 5000)
            except Exception:
                det = False
        _local.det = det
    return det or None


def find_faces(bgr: np.ndarray, min_score: float = 0.7, min_size: float = 0.035) -> list[tuple[float, float, float, float]]:
    """얼굴 [(x, y, w, h)] 0~1 좌표, 큰 순서. 화면 높이의 min_size 보다 작은 얼굴(배경 행인·인쇄물)은 뺀다."""
    det = yunet_detector()
    if det is None:
        return _haar_faces(bgr)
    h, w = bgr.shape[:2]
    try:
        det.setInputSize((w, h))
        _, faces = det.detect(bgr)
    except cv2.error:
        return []
    out = []
    for f in faces if faces is not None else []:
        if float(f[-1]) < min_score or f[3] / h < min_size:
            continue
        out.append((float(f[0] / w), float(f[1] / h), float(f[2] / w), float(f[3] / h)))
    return sorted(out, key=lambda b: -b[2] * b[3])


def upright_faces(bgr: np.ndarray) -> float:
    """눈이 입보다 위에 있는(똑바로 선) 얼굴이 얼마나 확실하게 보이는지."""
    det = yunet_detector()
    if det is None:
        return 0.0
    h, w = bgr.shape[:2]
    try:
        det.setInputSize((w, h))
        _, faces = det.detect(bgr)
    except cv2.error:
        return 0.0
    v = 0.0
    for f in faces if faces is not None else []:
        dx, dy = (f[10:12] + f[12:14]) / 2 - (f[4:6] + f[6:8]) / 2       # 눈 → 입
        if f[-1] >= 0.6 and f[3] / h >= 0.03 and dy > 0 and abs(dx) < 0.7 * dy:
            v += float(f[-1])
    return v


def _haar_faces(bgr: np.ndarray) -> list[tuple[float, float, float, float]]:
    """YuNet 모델을 못 받았을 때의 대체 검출."""
    try:
        gray = cv2.equalizeHist(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
        h, w = gray.shape
        side = max(24, min(w, h) // 10)
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        found = casc.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=7, minSize=(side, side))
        return sorted(((x / w, y / h, fw / w, fh / h) for x, y, fw, fh in found), key=lambda b: -b[2] * b[3])
    except Exception:
        return []


# ---------------------------------------------------------------- 중요한 영역 (어디를 보여 주고, 어디를 가리면 안 되나)

def importance_map(bgr: np.ndarray, faces=(), action: np.ndarray | None = None) -> np.ndarray:
    """GRID×GRID 중요도 지도 (합 1). 초점 맞은 윤곽 + 배경과 다른 색 + 움직임 + 얼굴 + 약한 가운데 선호."""
    s = cv2.resize(bgr, (96, 96), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(s, cv2.COLOR_BGR2Lab).astype(np.float32)
    g = lab[..., 0]
    edge = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    edge = cv2.GaussianBlur(edge, (0, 0), 3)
    # 테두리(가장자리) 색 = 배경으로 보고, 배경과 다른 색일수록 중요
    rim = np.concatenate([lab[:6].reshape(-1, 3), lab[-6:].reshape(-1, 3), lab[:, :6].reshape(-1, 3), lab[:, -6:].reshape(-1, 3)])
    bg = np.median(rim, axis=0)
    dist = np.sqrt((((cv2.GaussianBlur(lab, (0, 0), 2) - bg) * np.float32([0.5, 1.3, 1.3])) ** 2).sum(axis=2))

    def norm(a):
        p = float(np.percentile(a, 97))
        return np.clip(a / p, 0, 1) if p > 1e-3 else np.zeros_like(a)

    m = 0.55 * norm(edge) + 0.45 * norm(dist)
    if action is not None:
        a = cv2.GaussianBlur(cv2.resize(action.astype(np.float32), (96, 96), interpolation=cv2.INTER_AREA), (0, 0), 4)
        if float(a.max()) > 6:
            m += 0.35 * norm(a)
    yy, xx = np.mgrid[0:96, 0:96].astype(np.float32) / 95.0
    m *= 0.55 + 0.45 * np.exp(-(((xx - 0.5) / 0.42) ** 2 + ((yy - 0.5) / 0.46) ** 2))
    for (x, y, w, h) in list(faces)[:4]:
        cx, cy = x + w / 2, y + h / 2
        m += 2.2 * np.exp(-(((xx - cx) / max(0.03, w * 0.75)) ** 2 + ((yy - cy) / max(0.03, h * 0.75)) ** 2))
    m = cv2.resize(m, (GRID, GRID), interpolation=cv2.INTER_AREA)
    m = np.maximum(m, 0)
    t = float(m.sum())
    return (m / t if t > 1e-6 else np.full((GRID, GRID), 1.0 / GRID ** 2)).astype(np.float32)


def focus_point(imp: np.ndarray, faces=()) -> tuple[float, float]:
    """시선이 가야 할 점. 얼굴이 있으면 얼굴(여럿이면 가운데), 없으면 중요도의 무게중심."""
    if faces:
        big = faces[0][2] * faces[0][3]
        main = [f for f in faces if f[2] * f[3] > 0.35 * big][:4]
        x0, x1 = min(f[0] for f in main), max(f[0] + f[2] for f in main)
        y0, y1 = min(f[1] for f in main), max(f[1] + f[3] for f in main)
        return float((x0 + x1) / 2), float((y0 + y1) / 2)
    w = imp.astype(np.float64) ** 2
    t = w.sum()
    if t <= 0:
        return 0.5, 0.5
    c = (np.arange(GRID) + 0.5) / GRID
    x, y = float((w.sum(axis=0) * c).sum() / t), float((w.sum(axis=1) * c).sum() / t)
    return 0.5 + (x - 0.5) * 0.9, 0.5 + (y - 0.5) * 0.9


def fine_print(bgr: np.ndarray) -> float:
    """성분표·바코드처럼 잔글씨가 빽빽한 부분이 화면에서 차지하는 비율 0~1 (밝은 바탕만)."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hp = g - cv2.GaussianBlur(g, (0, 0), 1.2)
    band = cv2.GaussianBlur(np.abs(hp), (0, 0), 4)
    s = (hp > 3).astype(np.float32) - (hp < -3).astype(np.float32)
    flip = np.maximum(cv2.GaussianBlur(np.pad((np.abs(np.diff(s, axis=1)) > 1).astype(np.float32), ((0, 0), (0, 1))), (0, 0), 4.6),
                      cv2.GaussianBlur(np.pad((np.abs(np.diff(s, axis=0)) > 1).astype(np.float32), ((0, 1), (0, 0))), (0, 0), 4.6))
    m = (band > 8) & (flip > 0.14) & (cv2.GaussianBlur(g, (0, 0), 6) > 85)
    part = float(m.mean())
    if part < 0.10:
        return part
    # 프라이팬 점무늬·천 무늬처럼 규칙적인 무늬는 글씨가 아니다 (주파수가 몇 군데에 몰린다)
    n, tiles = 48, []
    for y in range(0, g.shape[0] - n + 1, n // 2):
        for x in range(0, g.shape[1] - n + 1, n // 2):
            if m[y:y + n, x:x + n].mean() > 0.6:
                tiles.append((y, x))
    if len(tiles) < 3:
        return part
    win = np.outer(np.hanning(n), np.hanning(n))
    yy, xx = np.mgrid[:n, :n] - n // 2
    ring = (np.hypot(yy, xx) > 4) & (np.hypot(yy, xx) < n / 2)
    flat = g - cv2.GaussianBlur(g, (0, 0), 6)
    peak = []
    for y, x in tiles[:: max(1, len(tiles) // 24)]:
        f = np.abs(np.fft.fftshift(np.fft.fft2(flat[y:y + n, x:x + n] * win)))[ring] ** 2
        peak.append(np.sort(f)[-8:].sum() / max(1e-9, f.sum()))
    return part * float(np.clip((0.27 - np.median(peak)) / 0.06, 0, 1))


def text_lines(bgr: np.ndarray) -> list[tuple[float, float, float, float]]:
    """가로로 길게 이어진 글자 줄 [(위, 아래, 왼쪽, 오른쪽)] 0~1. 자막·제목처럼 편집으로 넣은 큰 글자를 찾는다."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    grad = cv2.morphologyEx(g, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bw[grad < 48] = 0
    joined = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, w // 40), 1)))
    _, _, st, _ = cv2.connectedComponentsWithStats(joined)
    out = []
    for x, y, cw, ch, area in st[1:]:
        if not 0.018 * h <= ch <= 0.11 * h or cw < max(2.2 * ch, 0.08 * w) or area < 0.55 * cw * ch:
            continue
        if not 0.28 < (bw[y:y + ch, x:x + cw] > 0).mean() < 0.85:
            continue
        # 글자는 세로획이 많아 가로로 훑으면 밝기가 자주 뒤집힌다
        flips = (np.abs(np.diff(g[y:y + ch, x:x + cw].astype(np.float32), axis=1)) > 40).sum(axis=1).mean() / (cw / ch)
        if flips >= 1.6:
            out.append((y / h, (y + ch) / h, x / w, (x + cw) / w))
    return out


@dataclass
class BurnedText:
    """화면에 이미 박혀 있는 글자 띠."""
    top: float
    bottom: float
    left: float
    right: float
    share: float                   # 글자가 보이는 장면의 비율
    changing: bool                 # 내용이 바뀜 → 자막 (안 바뀌면 고정 제목·로고)


def burned_text(path: Path, info: VideoInfo, frames: int = 24) -> BurnedText | None:
    """편집으로 넣은 자막이 이미 있는지. 같은 높이에 가운데 정렬된 글자 줄이 여러 장면에서 되풀이되면 있다고 본다."""
    w, h = analysis_size(info.width, info.height, 640)

    def look(t: float):
        with FrameReader(path, info, w, h, float(t), 0.2, threads=1, flags="area") as rd:
            fr = rd.read()
        if fr is None:
            return None
        return cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), [q for q in text_lines(fr) if abs((q[2] + q[3]) / 2 - 0.5) < 0.12]

    seen = [r for r in parallel(look, list(np.linspace(0.03, 0.97, frames) * info.duration), workers=6) if r is not None]
    if len(seen) < 6:
        return None
    rows = np.zeros((len(seen), 100), bool)
    for i, (_, lines) in enumerate(seen):
        for q in lines:
            rows[i, max(0, int(q[0] * 100) - 1): int(q[1] * 100) + 2] = True
    hits = rows.sum(axis=0)
    y = int(np.argmax(hits))
    share = float(hits[y]) / len(seen)
    if share < 0.3:
        return None
    mine = [q for i, (_, lines) in enumerate(seen) for q in lines if q[0] * 100 - 6 <= y <= q[1] * 100 + 6]
    top, bottom = float(np.percentile([q[0] for q in mine], 10)), float(np.percentile([q[1] for q in mine], 90))
    left, right = float(min(q[2] for q in mine)), float(max(q[3] for q in mine))
    strips = [cv2.resize(g[int(top * h): max(int(top * h) + 4, int(bottom * h))], (160, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
              for i, (g, _) in enumerate(seen) if rows[i, y]]
    same = [float(np.corrcoef(a.ravel(), b.ravel())[0, 1]) for a, b in zip(strips, strips[1:]) if a.std() > 2 and b.std() > 2]
    return BurnedText(top, bottom, left, right, share, bool(same) and float(np.median(same)) < 0.75)


def importance_span(imp: np.ndarray, axis: str = "x", keep: float = 0.82) -> tuple[float, float]:
    """중요도의 keep 만큼을 담는 가장 좁은 범위 (0~1). 가로로 자를 때 얼마나 필요한지 판단."""
    p = imp.sum(axis=0 if axis == "x" else 1).astype(np.float64)
    p = np.maximum(p - np.percentile(p, 15), 0)
    if p.sum() <= 0:
        return 0.0, 1.0
    c = np.concatenate([[0], np.cumsum(p / p.sum())])
    best = (0, len(p))
    for i in range(len(p)):
        j = int(np.searchsorted(c, c[i] + keep - 1e-9))
        if j <= len(p) and j - i < best[1] - best[0]:
            best = (i, j)
    return best[0] / len(p), best[1] / len(p)


# ---------------------------------------------------------------- 영상 훑기

@dataclass
class Scan:
    """영상 하나를 훑은 결과. 배열은 모두 t(초)와 같은 길이."""

    fps: float
    t: np.ndarray
    sharp: np.ndarray            # log10(라플라시안 분산)
    luma: np.ndarray             # 평균 밝기 0~255
    clipped: np.ndarray          # 하얗게 날아간·검게 뭉개진 화소 비율
    cam: np.ndarray              # (N,4) 앞 프레임 → 이 프레임 카메라 움직임: dx, dy(폭 비율), 회전(rad), 확대(log)
    trust: np.ndarray            # (N,) 카메라 움직임 추정 신뢰도 0~1
    action: np.ndarray           # 카메라 움직임을 뺀 피사체 움직임 (0~255 평균 차이)
    cuts: list[float] = field(default_factory=list)       # 파일 안의 장면 전환 시각 (새 장면 첫 프레임)
    thumbs: list = field(default_factory=list)            # [(시각, 작은 그림)] 한눈에 보기용
    st: np.ndarray = field(default_factory=lambda: np.zeros(0))                  # 아래 표본들의 시각
    maps: np.ndarray = field(default_factory=lambda: np.zeros((0, GRID, GRID)))  # 중요도 지도
    focus: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))          # 시선 점
    faces: list[list[tuple[float, float, float, float]]] = field(default_factory=list)
    tone: np.ndarray = field(default_factory=lambda: np.zeros((0, 6)))           # 밝기 2·50·98% , 평균 B G R
    dup_ratio: float = 0.0       # 같은 그림이 반복된 비율 (느린 원본을 늘린 영상·AI 영상)
    quality: np.ndarray = field(default_factory=lambda: np.zeros(0))             # 0~1 프레임 품질
    speed: np.ndarray = field(default_factory=lambda: np.zeros(0))               # 카메라 이동 속도 (폭/초)
    shake: np.ndarray = field(default_factory=lambda: np.zeros(0))               # 손떨림 (폭 비율, RMS)
    fine: np.ndarray = field(default_factory=lambda: np.zeros(0))                # 잔글씨(성분표 등) 비율, st 와 같은 시각

    # ---- 구간 조회
    def idx(self, a: float, b: float) -> slice:
        i = int(np.searchsorted(self.t, a - 1e-6))
        j = int(np.searchsorted(self.t, b - 1e-6))
        i = min(i, max(0, len(self.t) - 1))
        return slice(i, max(i + 1, j))

    def sidx(self, a: float, b: float) -> slice:
        i = int(np.searchsorted(self.st, a - 1e-6))
        j = int(np.searchsorted(self.st, b - 1e-6))
        i = min(i, max(0, len(self.st) - 1))
        return slice(i, max(i + 1, j))

    def map_over(self, a: float, b: float) -> np.ndarray:
        if not len(self.maps):
            return np.full((GRID, GRID), 1.0 / GRID ** 2, np.float32)
        return self.maps[self.sidx(a, b)].mean(axis=0)

    def faces_over(self, a: float, b: float) -> list[tuple[float, float, float, float]]:
        return [f for fs in self.faces[self.sidx(a, b)] for f in fs] if self.faces else []

    def face_ratio(self, a: float, b: float) -> float:
        fs = self.faces[self.sidx(a, b)] if self.faces else []
        return sum(1 for f in fs if f) / len(fs) if fs else 0.0


_CELLS = 12  # 특징점을 고르게 뿌릴 칸 수 (한 방향)


def _spread_features(gray: np.ndarray, per_cell: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """화면을 칸으로 나눠 칸마다 특징점을 고른다. 글자 많은 제품에만 몰리지 않고 배경도 잡힌다."""
    e = cv2.cornerMinEigenVal(cv2.GaussianBlur(gray, (0, 0), 0.8), 5)
    e = np.where(e >= cv2.dilate(e, np.ones((7, 7), np.uint8)) - 1e-12, e, 0)  # 봉우리만
    h, w = gray.shape
    m = 6
    e[:m] = e[-m:] = 0
    e[:, :m] = e[:, -m:] = 0
    ys, xs = np.nonzero(e > 6e-5)
    if len(xs) == 0:
        return np.zeros((0, 2), np.float32), np.zeros(0, int)
    v = e[ys, xs]
    cell = (ys * _CELLS // h) * _CELLS + xs * _CELLS // w
    order = np.lexsort((-v, cell))
    c = cell[order]
    first = np.concatenate([[True], c[1:] != c[:-1]])
    rank = np.arange(len(c)) - np.maximum.accumulate(np.where(first, np.arange(len(c)), 0))
    keep = order[rank < per_cell]
    return np.stack([xs[keep], ys[keep]], 1).astype(np.float32), cell[keep]


def _camera_motion(prev: np.ndarray, cur: np.ndarray) -> tuple[np.ndarray, float, np.ndarray]:
    """두 회색 프레임 사이 카메라 움직임. ([dx,dy,회전,log확대] 화소 단위, 신뢰도, 2x3 행렬).

    움직이는 덩어리가 둘(배경 / 손에 든 제품)이면 화면에 더 넓게 퍼진 쪽을 카메라로 본다.
    """
    eye = np.float32([[1, 0, 0], [0, 1, 0]])
    zero = np.zeros(4, np.float64)
    pts, cell = _spread_features(prev)
    if len(pts) < 12:
        return zero, 0.0, eye
    nxt, ok, _ = cv2.calcOpticalFlowPyrLK(prev, cur, pts[:, None], None, winSize=(17, 17), maxLevel=3,
                                          criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 15, 0.03))
    good = ok.ravel() == 1
    a, b, cell = pts[good], nxt[good].reshape(-1, 2), cell[good]
    total_cells = len(np.unique(cell))
    if len(a) < 10 or total_cells < 6:
        return zero, 0.0, eye
    h, w = prev.shape
    c = np.array([w / 2, h / 2])
    rim = np.isin(cell % _CELLS, (0, 1, _CELLS - 2, _CELLS - 1)) | np.isin(cell // _CELLS, (0, 1, _CELLS - 2, _CELLS - 1))
    best = None
    left = np.ones(len(a), bool)
    for _ in range(2):
        if left.sum() < 10:
            break
        idx = np.flatnonzero(left)
        m, inl = cv2.estimateAffinePartial2D(a[idx], b[idx], method=cv2.RANSAC, ransacReprojThreshold=1.0,
                                             maxIters=300, confidence=0.99)
        if m is None:
            break
        got = idx[inl.ravel() == 1]
        cover = len(np.unique(cell[got])) / total_cells
        rim_cover = len(np.unique(cell[got][rim[got]])) / max(1, len(np.unique(cell[rim])))
        score = cover + 0.8 * rim_cover           # 가장자리까지 퍼진 쪽 = 배경
        if best is None or score > best[0]:
            best = (score, m, cover)
        left[got] = False
        if cover > 0.6:
            break
    if best is None:
        return zero, 0.0, eye
    _, m, cover = best
    s = float(np.hypot(m[0, 0], m[1, 0]))
    ang = float(np.arctan2(m[1, 0], m[0, 0]))
    # 화면 가운데가 얼마나 움직였는지로 이동량을 잰다 (회전·확대와 섞이지 않게)
    d = m[:, :2] @ c + m[:, 2] - c
    if not (0.7 < s < 1.4) or abs(ang) > 0.35 or np.hypot(*d) > 0.5 * w:
        return zero, 0.0, eye
    return np.array([d[0], d[1], ang, np.log(s)]), float(cover), m.astype(np.float32)


def scan_video(path: Path, info: VideoInfo, detail_fps: float | None = None, start: float = 0.0,
               length: float | None = None) -> Scan:
    """영상 전체(또는 구간)를 작은 크기로 훑는다. 10초 클립이면 2~3초 걸린다."""
    w, h = analysis_size(info.width, info.height)
    dur = length if length is not None else max(0.0, info.duration - start)
    base = info.fps
    # 짧은 클립은 모든 프레임(반복 프레임까지 확인), 긴 영상은 띄엄띄엄
    rate = base if (dur <= 90 and base <= 31) else min(base / 2 if base > 31 else base, 15.0) if dur <= 400 else 6.0
    if detail_fps:
        rate = min(base, detail_fps)
    step = max(1, int(round(rate / 15.0)))      # 카메라 움직임은 초당 15번이면 충분
    sample_every = max(1, int(round(rate / 3.0 / step)))  # 얼굴·중요도는 초당 3번

    T, sharp, luma, clipped, cam, trust, action = [], [], [], [], [], [], []
    ST, maps, focus, faces, tone, fine = [], [], [], [], [], []
    raw_d, dups, frames_seen = [], 0, 0
    prev_full = prev = None
    many = int(np.clip(dur * 0.8, 4, 24))
    look = list((np.arange(many) + 0.5) * dur / many)      # 한눈에 보기 그림을 뽑을 시각들
    thumbs = []
    moving = []
    k = 0
    with FrameReader(path, info, w, h, start, length, fps=rate, threads=0, flags="area") as rd:
        for i, bgr in enumerate(rd):
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            if prev_full is not None:
                d = float(cv2.absdiff(gray, prev_full).mean())
                moving.append(d)
                frames_seen += 1
            prev_full = gray
            if i % step:
                continue
            t = i / rate
            T.append(t)
            if look and t >= look[0]:
                thumbs.append((t, bgr.copy()))
                while look and look[0] <= t:
                    look.pop(0)
            sharp.append(np.log10(float(cv2.Laplacian(gray, cv2.CV_32F).var()) + 1.0))
            luma.append(float(gray.mean()))
            clipped.append(float(((gray > 250) | (gray < 5)).mean()))
            diffmap = None
            if prev is None:
                cam.append(np.zeros(4)); trust.append(1.0); action.append(0.0); raw_d.append(0.0)
            else:
                mv, tr, m = _camera_motion(prev, gray)
                raw = cv2.absdiff(gray, prev)
                raw_d.append(float(cv2.GaussianBlur(raw, (0, 0), 2).mean()))
                if tr > 0.25:
                    warped = cv2.warpAffine(prev, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                    diffmap = cv2.absdiff(cv2.GaussianBlur(gray, (0, 0), 1.2), cv2.GaussianBlur(warped, (0, 0), 1.2))
                    act = float(diffmap[h // 12: -h // 12, w // 12: -w // 12].mean())
                else:
                    diffmap, act = raw, float(raw.mean()) * 0.5
                cam.append(np.array([mv[0] / w, mv[1] / w, mv[2], mv[3]]) * (rate / step) / 1.0)  # 초당 값으로 저장
                trust.append(tr)
                action.append(act)
            if k % sample_every == 0:
                fs = find_faces(bgr)
                imp = importance_map(bgr, fs, diffmap)
                ST.append(t); maps.append(imp); faces.append(fs); focus.append(focus_point(imp, fs))
                fine.append(fine_print(bgr))
                p = np.percentile(gray, [2, 50, 98])
                tone.append([*p, *bgr.reshape(-1, 3).mean(axis=0)])
            prev = gray
            k += 1
    if not T:
        raise ValueError(f"영상에서 프레임을 읽지 못했습니다: {Path(path).name}")

    if rate >= base - 0.5 and len(moving) > 10:
        mv = np.asarray(moving)
        live = float(np.percentile(mv, 80))
        if live > 0.8:  # 실제로 움직이는 영상인데 앞 프레임과 똑같은 프레임이 많으면 '늘린 영상'
            dups = float((mv < max(0.12, live * 0.06)).mean())
    sc = Scan(rate / step, np.asarray(T), np.asarray(sharp), np.asarray(luma), np.asarray(clipped), np.asarray(cam),
              np.asarray(trust), np.asarray(action), st=np.asarray(ST), maps=np.asarray(maps, np.float32),
              focus=np.asarray(focus), faces=faces, tone=np.asarray(tone), dup_ratio=float(dups), fine=np.asarray(fine), thumbs=thumbs)
    _steady_faces(sc)
    sc.cuts = _exact_cuts(path, info, _internal_cuts(np.asarray(raw_d), sc), 1.0 / sc.fps)
    _judge(sc)
    return sc


def _steady_faces(sc: Scan) -> None:
    """앞뒤 표본(±0.7초)에서도 비슷한 자리에 있는 얼굴만 남긴다. 잠깐 스친 오검출이 화면을 끌고 다니지 않게."""
    n = len(sc.faces)
    if n < 3:
        return
    keep = []
    for i, fs in enumerate(sc.faces):
        ok = []
        for f in fs:
            c = (f[0] + f[2] / 2, f[1] + f[3] / 2)
            near = [g for j in (i - 2, i - 1, i + 1, i + 2) if 0 <= j < n for g in sc.faces[j]]
            if sum(abs(g[0] + g[2] / 2 - c[0]) < 0.6 * f[2] + 0.05 and abs(g[1] + g[3] / 2 - c[1]) < 0.6 * f[3] + 0.05
                   and 0.5 < g[2] / max(1e-6, f[2]) < 2 for g in near) >= 2:
                ok.append(f)
        keep.append(ok)
    for i, (old, new) in enumerate(zip(sc.faces, keep)):
        if old and not new:
            sc.focus[i] = focus_point(sc.maps[i], ())
    sc.faces = keep


def _internal_cuts(d: np.ndarray, sc: Scan) -> list[float]:
    """파일 안의 장면 전환: 앞뒤보다 확 튀는 변화 + 카메라 움직임으로 설명되지 않음."""
    out = []
    n = len(d)
    r = max(2, int(sc.fps * 0.4))
    for i in range(1, n):
        lo, hi = max(1, i - r), min(n, i + r + 1)
        around = np.concatenate([d[lo:i], d[i + 1:hi]])
        base = float(np.median(around)) if len(around) else 0.0
        if d[i] > 14 and d[i] > 3.2 * base + 4 and sc.trust[i] < 0.45:
            if not out or sc.t[i] - out[-1] > 0.25:
                out.append(float(sc.t[i]))
    return out


def _exact_cuts(path: Path, info: VideoInfo, cuts: list[float], step: float) -> list[float]:
    """띄엄띄엄 보고 찾은 장면 전환을 원본 프레임 하나까지 좁힌다 (새 장면 첫 프레임의 시각)."""
    if not cuts or step <= 1.05 / info.fps:
        return cuts
    w, h = analysis_size(info.width, info.height, 160)

    def one(c: float) -> float:
        k0 = max(0, int(round((c - step) * info.fps)) - 1)
        prev, best = None, (-1.0, c)
        with FrameReader(path, info, w, h, max(0.0, (k0 - 0.5) / info.fps), step + 3 / info.fps, gray=True, threads=1, flags="area") as rd:
            for i, g in enumerate(rd):
                if prev is not None:
                    d = float(cv2.absdiff(g, prev).mean())
                    if d > best[0]:
                        best = (d, (k0 + i) / info.fps)
                prev = g
        return best[1]

    return sorted(set(parallel(one, cuts, workers=4)))


def _judge(sc: Scan) -> None:
    """프레임 품질 0~1: 선명하고, 안 흔들리고, 휙 돌리지 않고, 노출이 괜찮을수록 높다."""
    dt = 1.0 / sc.fps
    v = sc.cam[:, :2].copy()                      # 폭/초
    v[sc.trust < 0.25] = 0
    path = np.cumsum(v * dt, axis=0)
    smooth = gaussian_smooth(path, 0.15 * sc.fps)   # 이보다 빠른 떨림만 '흔들림' (느린 이동은 카메라 워크)
    hp = path - smooth
    sc.shake = np.sqrt(gaussian_smooth((hp ** 2).sum(axis=1), 0.3 * sc.fps))
    sv = np.gradient(smooth, dt, axis=0) if len(smooth) > 2 else np.zeros_like(smooth)
    zoom = np.abs(gaussian_smooth(sc.cam[:, 3], 0.25 * sc.fps))
    sc.speed = np.hypot(sv[:, 0], sv[:, 1]) + 0.5 * zoom
    top = float(np.percentile(sc.sharp, 92))
    s = np.clip(1.0 - (top - sc.sharp) / 0.75, 0, 1)            # 같은 클립의 가장 선명한 프레임 대비
    s *= np.clip((sc.sharp - 0.6) / 0.9, 0.15, 1)               # 절대적으로 뭉개진 그림
    stable = np.exp(-(sc.speed / 0.55) ** 2) * np.exp(-(sc.shake / 0.022) ** 2)
    lost = np.where(sc.trust < 0.2, 0.55, 1.0)                  # 추정이 안 될 만큼 휙 지나간 프레임
    expo = np.clip((sc.luma - 14) / 30, 0.1, 1) * np.clip((250 - sc.luma) / 25, 0.1, 1) * np.clip(1.25 - sc.clipped, 0.3, 1)
    q = (0.55 * s + 0.45) * stable * lost * expo
    sc.quality = np.clip(gaussian_smooth(q, 0.12 * sc.fps), 0, 1)


def camera_path(path: Path, info: VideoInfo, start: float, length: float, fps: float) -> tuple[np.ndarray, np.ndarray]:
    """안정화용: 구간의 프레임마다 카메라 위치 (누적 dx, dy: 폭 비율 · 회전 · log 확대) 와 신뢰도."""
    w, h = analysis_size(info.width, info.height, 480)
    prev, acc = None, np.zeros(4)
    P, R = [], []
    with FrameReader(path, info, w, h, start, length, fps=fps, gray=True, threads=2, flags="area") as rd:
        for g in rd:
            if prev is None:
                R.append(1.0)
            else:
                mv, tr, _ = _camera_motion(prev, g)
                acc = acc + np.array([mv[0] / w, mv[1] / w, mv[2], mv[3]])
                R.append(tr)
            P.append(acc.copy())
            prev = g
    return np.asarray(P).reshape(-1, 4), np.asarray(R)


# ---------------------------------------------------------------- 구간 고르기

def _boundaries(sc: Scan, duration: float) -> list[tuple[float, float]]:
    """장면 전환으로 나뉜 '한 컷' 구간들. 컷을 걸쳐서 쓰지 않는다."""
    edges = [0.0, *sc.cuts, duration]
    return [(a + (0.07 if a > 0 else 0.0), b - (0.07 if b < duration else 0.0)) for a, b in zip(edges, edges[1:])
            if b - a > 0.3]


@dataclass
class Window:
    start: float
    end: float
    score: float

    @property
    def length(self) -> float:
        return self.end - self.start


def score_window(sc: Scan, a: float, b: float, label: bool = False) -> float:
    """구간 점수. 평균 품질 + 가장 나쁜 순간 + 볼거리(움직임·얼굴) + 시작·끝이 차분한지.
    성분표처럼 잔글씨만 가득한 구간은 감점한다 (label=True 면 성분 이야기라 그대로 둔다)."""
    s = sc.idx(a, b)
    q = sc.quality[s]
    act = np.clip(gaussian_smooth(sc.action, 0.2 * sc.fps)[s] / 9.0, 0, 1)
    base = 0.55 * float(q.mean()) + 0.35 * float(np.percentile(q, 8))
    life = 0.12 * float(act.mean()) + 0.10 * sc.face_ratio(a, b)
    e = max(1, int(0.15 * sc.fps))
    calm = 0.06 * (float(q[:e].mean()) + float(q[-e:].mean())) / 2
    dull = 0.0
    if not label and len(sc.fine):
        dull = 0.30 * float(np.clip((sc.fine[sc.sidx(a, b)].mean() - 0.12) / 0.18, 0, 1))
    return base + life + calm - dull


def best_windows(sc: Scan, duration: float, length: float, avoid: list[tuple[float, float]] = (),
                 limit: int = 6, step: float = 0.1, label: bool = False) -> list[Window]:
    """length 초짜리 좋은 구간들 (점수 순, 서로 겹치지 않게). 이미 쓴 구간(avoid)은 크게 감점."""
    cands: list[Window] = []
    for lo, hi in _boundaries(sc, duration):
        span = hi - lo
        L = min(length, span)
        if L < 0.35:
            continue
        n = max(1, int((span - L) / step) + 1)
        for k in range(n):
            a = min(lo + k * step, hi - L)
            v = score_window(sc, a, a + L, label)
            if L < length - 0.05:                       # 필요한 길이보다 짧은 컷
                v -= 0.5 * (1 - L / length)
            for x0, x1 in avoid:
                v -= 0.9 * max(0.0, min(a + L, x1) - max(a, x0)) / L
            if a < 0.25 and duration > length + 0.6:    # 녹화 버튼 누르는 흔들림
                v -= 0.05
            if a + L > duration - 0.25 and duration > length + 0.6:
                v -= 0.05
            cands.append(Window(a, a + L, v))
    cands.sort(key=lambda c: -c.score)
    out: list[Window] = []
    for c in cands:
        if all(min(c.end, o.end) - max(c.start, o.start) < 0.25 * c.length for o in out):
            out.append(c)
        if len(out) >= limit:
            break
    return out


def clip_grade(sc: Scan, duration: float) -> tuple[float, str]:
    """클립 전체가 쓸 만한지 (0~1) 와 이유. 0.35 아래면 자동 배정에서 뺀다."""
    w = best_windows(sc, duration, min(1.6, max(0.5, duration * 0.8)), limit=1, label=True)
    best = w[0].score if w else 0.0
    why = []
    if float(np.median(sc.speed)) > 0.45:
        why.append("카메라가 계속 빠르게 움직임")
    if float(np.median(sc.shake)) > 0.016:
        why.append("많이 흔들림")
    if float(np.percentile(sc.sharp, 80)) < 1.1:
        why.append("초점이 흐림")
    if float(np.median(sc.luma)) < 28:
        why.append("너무 어두움")
    if duration < 0.8:
        why.append("너무 짧음")
    return best, " · ".join(why)


# ---------------------------------------------------------------- 연달아 찍은 사진

def view_features(bgr: np.ndarray, side: int = 640):
    """사진의 특징점 (같은 자리에서 찍었는지 비교할 때 쓴다)."""
    h, w = bgr.shape[:2]
    k = side / max(h, w)
    g = cv2.cvtColor(cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else bgr, cv2.COLOR_BGR2GRAY)
    pts, desc = cv2.ORB_create(700).detectAndCompute(g, None)
    return np.float32([q.pt for q in pts]).reshape(-1, 2), desc, max(g.shape)


def same_view(a, b, share: float = 0.30, shift: float = 0.14) -> bool:
    """거의 같은 자리·구도에서 연달아 찍은 두 장인지 (view_features 결과 둘).
    share = 서로 맞아야 할 특징점의 비율, shift = 화면이 움직여도 되는 거리 (긴 변 비율)."""
    (pa, da, sa), (pb, db, _) = a, b
    if da is None or db is None or min(len(pa), len(pb)) < 40:
        return False
    hit = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    if len(hit) < 30:
        return False
    x, y = pa[[h.queryIdx for h in hit]], pb[[h.trainIdx for h in hit]]
    M, inside = cv2.estimateAffinePartial2D(x, y, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None or inside.sum() < share * min(len(pa), len(pb)):
        return False
    size = float(np.hypot(M[0, 0], M[1, 0]))
    mid = M @ np.array([x[:, 0].mean(), x[:, 1].mean(), 1.0])
    move = float(np.hypot(mid[0] - x[:, 0].mean(), mid[1] - x[:, 1].mean())) / sa
    return 0.88 < size < 1.14 and move < shift
