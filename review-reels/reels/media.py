"""사진·영상 불러오기와 자동 분석.

- 사진: EXIF 회전 보정, HEIC 변환, 피사체 중심(saliency) 추정
- 영상: 초당 4장 샘플로 선명도·움직임 점수 → 가장 좋은 구간 자동 선택,
        프레임별 피사체 중심 → 세로 크롭 시 카메라가 피사체를 따라가게 함
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import ff
from .config import IMAGE_EXTS, VIDEO_EXTS, ensure_dir

try:  # 아이폰 HEIC 사진 지원 (선택)
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover
    pass

from PIL import Image, ImageOps

ANALYSIS_SIZE = 192


@dataclass
class Media:
    index: int
    src: Path
    path: Path
    kind: str  # "image" | "video"
    width: int
    height: int
    duration: float = 0.0
    has_audio: bool = False
    center: tuple[float, float] = (0.5, 0.5)
    has_face: bool = False
    sample_fps: float = 4.0
    scores: np.ndarray | None = None
    centers: np.ndarray | None = None  # (N, 2) 정규화 좌표
    preview: Path | None = None
    keyframes: list[Path] = field(default_factory=list)

    @property
    def aspect(self) -> float:
        return self.width / max(1, self.height)

    def describe(self) -> str:
        if self.kind == "video":
            return f"동영상 {self.duration:.1f}초 ({self.width}x{self.height})"
        return f"사진 ({self.width}x{self.height})"


# ---------------------------------------------------------------- 분석 도우미

def _box(a: np.ndarray, r: int) -> np.ndarray:
    """누적합 기반 박스 블러 (반경 r)."""
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(p, axis=0)
    c = np.vstack([np.zeros((1, c.shape[1]), c.dtype), c])
    a1 = c[2 * r + 1:] - c[: -2 * r - 1]
    c = np.cumsum(a1, axis=1)
    c = np.hstack([np.zeros((c.shape[0], 1), c.dtype), c])
    a2 = c[:, 2 * r + 1:] - c[:, : -2 * r - 1]
    return a2 / float((2 * r + 1) ** 2)


def _center_of_interest(gray: np.ndarray, motion: np.ndarray | None = None) -> tuple[float, float]:
    g = gray.astype(np.float32)
    e = np.abs(np.diff(g, axis=1))[:-1, :] + np.abs(np.diff(g, axis=0))[:, :-1]
    if motion is not None:
        e = e + 2.0 * motion[:-1, :-1]
    e = _box(e, 6)
    w = e * e
    tot = float(w.sum())
    if tot <= 1e-6:
        return 0.5, 0.5
    h, wd = w.shape
    cx = float((w.sum(axis=0) * np.arange(wd)).sum() / tot) / max(1, wd - 1)
    cy = float((w.sum(axis=1) * np.arange(h)).sum() / tot) / max(1, h - 1)
    # 가운데 쪽으로 살짝 당겨서 과한 쏠림 방지
    return 0.5 + (cx - 0.5) * 0.8, 0.5 + (cy - 0.5) * 0.8


# ---------------------------------------------------------------- 사진

def _prepare_image(m_idx: int, src: Path, out_dir: Path) -> Media:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((3200, 3200), Image.LANCZOS)
        path = out_dir / f"m{m_idx:02d}.jpg"
        im.save(path, "JPEG", quality=92)
        prev = im.copy()
        prev.thumbnail((768, 768), Image.LANCZOS)
        preview = out_dir / f"m{m_idx:02d}_preview.jpg"
        prev.save(preview, "JPEG", quality=82)
        small = im.convert("L").resize((ANALYSIS_SIZE, ANALYSIS_SIZE), Image.BILINEAR)
        face = _face_center(im)
        center = face or _center_of_interest(np.asarray(small))
        return Media(m_idx, src, path, "image", im.width, im.height, center=center,
                     has_face=face is not None, preview=preview, keyframes=[preview])


# ---------------------------------------------------------------- 얼굴 찾기
MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
YUNET_FILE = "face_detection_yunet_2023mar.onnx"
YUNET_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")
_yunet = None


def _yunet_detector():
    """OpenCV YuNet 얼굴 검출기 (처음 한 번 230KB 모델을 내려받음). 실패하면 None."""
    global _yunet
    if _yunet is not None:
        return _yunet or None
    _yunet = False
    try:
        import shutil
        import urllib.request

        import cv2

        path = MODEL_DIR / YUNET_FILE
        if not path.exists():
            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            with urllib.request.urlopen(YUNET_URL, timeout=30) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
            if tmp.stat().st_size < 100_000:  # LFS 포인터 등 잘못 받은 경우
                tmp.unlink(missing_ok=True)
                return None
            tmp.replace(path)
        _yunet = cv2.FaceDetectorYN.create(str(path), "", (320, 320), 0.6, 0.3, 5000)
    except Exception:
        _yunet = False
    return _yunet or None


def _face_center(im: Image.Image) -> tuple[float, float] | None:
    """사람이 나오는 사진은 얼굴을 기준으로 자른다 (OpenCV 가 있으면).
    YuNet(고개 숙임·옆얼굴도 잘 찾음) → Haar(모델 다운로드가 안 될 때) 순서."""
    try:
        import cv2
    except ImportError:
        return None
    small = im.copy()
    small.thumbnail((640, 640))
    det = _yunet_detector()
    if det is not None:
        try:
            bgr = np.ascontiguousarray(np.asarray(small.convert("RGB"))[:, :, ::-1])
            h, w = bgr.shape[:2]
            det.setInputSize((w, h))
            _, faces = det.detect(bgr)
            if faces is not None and len(faces):
                f = max(faces, key=lambda r: r[2] * r[3])
                return float((f[0] + f[2] / 2) / w), float((f[1] + f[3] / 2) / h)
            return None
        except Exception:
            pass
    try:
        gray = cv2.equalizeHist(np.asarray(small.convert("L")))
        h, w = gray.shape
        min_side = max(24, min(w, h) // 10)
        found = []
        for name, flip in (("haarcascade_frontalface_default.xml", False),
                           ("haarcascade_profileface.xml", False), ("haarcascade_profileface.xml", True)):
            casc = cv2.CascadeClassifier(cv2.data.haarcascades + name)
            img = np.ascontiguousarray(gray[:, ::-1]) if flip else gray
            for (x, y, fw, fh) in casc.detectMultiScale(img, scaleFactor=1.1, minNeighbors=6,
                                                        minSize=(min_side, min_side)):
                if flip:
                    x = w - x - fw
                found.append((fw * fh, (x + fw / 2) / w, (y + fh / 2) / h))
        if not found:
            return None
        _, cx, cy = max(found)  # 가장 큰 얼굴
        return float(cx), float(cy)
    except Exception:
        return None


# ---------------------------------------------------------------- 영상

def _video_stream_info(info: dict) -> tuple[int, int, bool]:
    vs = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if vs is None:
        raise ff.FFmpegError("영상 트랙이 없습니다.")
    w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
    rot = 0
    for sd in vs.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if not rot and vs.get("tags", {}).get("rotate"):
        rot = int(float(vs["tags"]["rotate"]))
    if abs(rot) % 180 == 90:
        w, h = h, w
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    return w, h, has_audio


def _sample_frames(path: Path, fps: float) -> np.ndarray:
    n = ANALYSIS_SIZE
    raw = ff.run(
        ["-i", str(path), "-an", "-vf", f"fps={fps:.4f},scale={n}:{n},format=gray",
         "-f", "rawvideo", "pipe:1"],
        capture=True,
    )
    frames = np.frombuffer(raw, dtype=np.uint8)
    count = frames.size // (n * n)
    return frames[: count * n * n].reshape(count, n, n)


def _prepare_video(m_idx: int, src: Path, out_dir: Path) -> Media:
    info = ff.probe(src)
    w, h, has_audio = _video_stream_info(info)
    duration = float(info.get("format", {}).get("duration") or 0.0)
    fps = 4.0 if duration <= 180 else max(0.5, 720.0 / max(duration, 1.0))
    frames = _sample_frames(src, fps)
    if len(frames) == 0:
        raise ff.FFmpegError(f"영상에서 프레임을 읽지 못했습니다: {src.name}")
    f = frames.astype(np.float32)

    lap = 4 * f[:, 1:-1, 1:-1] - f[:, :-2, 1:-1] - f[:, 2:, 1:-1] - f[:, 1:-1, :-2] - f[:, 1:-1, 2:]
    sharp = lap.reshape(len(f), -1).var(axis=1)
    diffs = np.abs(np.diff(f, axis=0))
    motion = diffs.reshape(len(diffs), -1).mean(axis=1) if len(diffs) else np.zeros(0)
    motion = np.concatenate([[motion[0] if len(motion) else 0.0], motion])
    bright = f.reshape(len(f), -1).mean(axis=1)

    sh = np.clip(sharp / (np.percentile(sharp, 90) + 1e-6), 0, 1.2)
    p90m = np.percentile(motion, 90)
    mo = np.clip(motion / (p90m + 1e-6), 0, 1.0) if p90m > 0.5 else np.zeros_like(motion)
    dark = np.clip((bright - 20) / 40.0, 0.2, 1.0)
    scores = (0.6 * sh + 0.4 * mo) * dark

    centers = np.zeros((len(f), 2), np.float32)
    for i in range(len(f)):
        mot = np.abs(f[i] - f[i - 1]) if i > 0 else None
        centers[i] = _center_of_interest(f[i], mot)

    # 미리보기 / Claude 에 보여줄 대표 프레임 (점수 상위, 서로 떨어진 시점)
    order = np.argsort(-scores)
    picks: list[int] = []
    for i in order:
        if all(abs(int(i) - p) > fps * max(1.0, duration / 6) for p in picks):
            picks.append(int(i))
        if len(picks) >= 3:
            break
    picks.sort()
    keyframes = []
    for k, i in enumerate(picks):
        t = min(max(0.0, i / fps), max(0.0, duration - 0.1))
        kp = out_dir / f"m{m_idx:02d}_key{k}.jpg"
        ff.run(["-ss", f"{t:.3f}", "-i", str(src), "-frames:v", "1",
                "-vf", "scale=768:768:force_original_aspect_ratio=decrease", "-q:v", "3", str(kp)])
        keyframes.append(kp)

    return Media(m_idx, src, src, "video", w, h, duration=duration, has_audio=has_audio,
                 sample_fps=fps, scores=scores, centers=centers,
                 preview=keyframes[0] if keyframes else None, keyframes=keyframes)


def prepare_media(paths: list[Path], work_dir: Path, log=print) -> list[Media]:
    out_dir = ensure_dir(work_dir / "media")
    items: list[Media] = []
    for i, p in enumerate(paths):
        ext = p.suffix.lower()
        log(f"[{i + 1}/{len(paths)}] 분석 중: {p.name}")
        if ext in IMAGE_EXTS:
            items.append(_prepare_image(i, p, out_dir))
        elif ext in VIDEO_EXTS:
            items.append(_prepare_video(i, p, out_dir))
        else:
            log(f"  지원하지 않는 형식이라 건너뜀: {p.name}")
            continue
        items[-1].index = len(items) - 1
    if not items:
        raise ValueError("사용할 수 있는 사진·영상이 없습니다.")
    return items


# ---------------------------------------------------------------- 구간 선택

def choose_segment(m: Media, length: float, used: list[tuple[float, float]]) -> tuple[float, float]:
    """영상에서 length 초짜리 가장 좋은 구간 (시작, 실제 길이) 를 고른다."""
    if m.kind != "video" or m.scores is None:
        return 0.0, length
    if m.duration <= length + 0.05:
        return 0.0, m.duration
    fps = m.sample_fps
    n = len(m.scores)
    win = max(1, int(round(length * fps)))
    skip = min(int(0.3 * fps), max(0, n - win))
    best, best_i = -1e9, skip
    for i in range(skip, max(skip, n - win) + 1):
        s0, s1 = i / fps, i / fps + length
        val = float(m.scores[i: i + win].mean())
        for a, b in used:
            ov = max(0.0, min(s1, b) - max(s0, a))
            val -= 0.8 * ov / length
        if val > best:
            best, best_i = val, i
    start = min(best_i / fps, max(0.0, m.duration - length - 0.05))
    return start, length


def track_points(m: Media, start: float, length: float, step: float = 0.5) -> list[tuple[float, float]]:
    """구간 안의 (상대시간, 가로 중심) 키포인트. 부드럽게 평활화."""
    if m.centers is None or len(m.centers) == 0:
        return [(0.0, 0.5)]
    fps = m.sample_fps
    i0 = int(start * fps)
    i1 = max(i0 + 1, int((start + length) * fps) + 1)
    xs = m.centers[i0:i1, 0].astype(np.float64)
    if len(xs) == 0:
        return [(0.0, float(m.centers[-1, 0]))]
    k = min(len(xs), max(1, int(fps * 1.5)))
    if k > 1:
        pad = np.pad(xs, (k // 2, k - 1 - k // 2), mode="edge")
        xs = np.convolve(pad, np.ones(k) / k, mode="valid")
    pts = []
    t = 0.0
    while t <= length + 1e-6:
        j = min(len(xs) - 1, int(t * fps))
        pts.append((t, float(xs[j])))
        t += step
    # 움직임이 거의 없으면 고정 카메라
    if max(p[1] for p in pts) - min(p[1] for p in pts) < 0.04:
        avg = sum(p[1] for p in pts) / len(pts)
        return [(0.0, avg)]
    return pts


def face_track(path: Path, start: float, length: float, src_size: tuple[int, int], fps: float = 2.0,
               fallback_x: float = 0.5) -> list[tuple[float, float]]:
    """구간 안에서 얼굴(없으면 화면에서 눈에 띄는 곳)을 따라가는 가로 중심 (상대시간, 0~1).

    세로(9:16)로 자를 때 카메라가 말하는 사람을 따라가게 한다. 부드럽게 평활화하고, 거의 안 움직이면 고정.
    """
    w0, h0 = src_size
    w = 480
    h = max(2, int(round(w * h0 / max(1, w0) / 2)) * 2)
    raw = ff.run(["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path), "-an",
                  "-vf", f"fps={fps:.3f},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                 capture=True)
    n = len(raw) // (w * h * 3)
    if n == 0:
        return [(0.0, fallback_x)]
    frames = np.frombuffer(raw[: n * w * h * 3], np.uint8).reshape(n, h, w, 3)
    xs = np.zeros(n)
    is_face = np.zeros(n, bool)
    prev = None
    for i, fr in enumerate(frames):
        im = Image.fromarray(fr)
        small = np.asarray(im.convert("L").resize((ANALYSIS_SIZE, ANALYSIS_SIZE)), np.float32)
        c = _face_center(im)
        if c is not None:
            xs[i], is_face[i] = c[0], True
        else:
            xs[i] = _center_of_interest(small, np.abs(small - prev) if prev is not None else None)[0]
        prev = small
    if is_face.any():  # 얼굴이 한 번이라도 나오면 얼굴 위치만 이어서 쓴다 (얼굴 없는 프레임은 보간)
        idx = np.flatnonzero(is_face)
        xs = np.interp(np.arange(n), idx, xs[idx])
    k = min(n, max(1, int(fps * 1.5)))
    if k > 1:
        pad = np.pad(xs, (k // 2, k - 1 - k // 2), mode="edge")
        xs = np.convolve(pad, np.ones(k) / k, mode="valid")
    pts = [(i / fps, float(x)) for i, x in enumerate(xs)]
    if max(p[1] for p in pts) - min(p[1] for p in pts) < 0.04:
        return [(0.0, sum(p[1] for p in pts) / len(pts))]
    return pts
