"""시험용 소재 만들기: 그림을 직접 그려 만든 짧은 영상·사진·음악 (인터넷·실제 촬영본 필요 없음)."""

from __future__ import annotations

import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["WAN_HOME"], os.environ["WAN_URL"] = str(Path(tempfile.gettempdir()) / "wan_not_here"), ""     # 이 PC 에 깔린 Wan 2.2 를 시험에 쓰지 않는다

from reels import ff  # noqa: E402
from reels.audio import encode  # noqa: E402

FPS = 30


@lru_cache(maxsize=None)
def folder() -> Path:
    """시험이 끝날 때까지 쓰는 임시 폴더."""
    d = tempfile.TemporaryDirectory(prefix="reels_test_")
    folder.keep = d                                        # 프로그램이 끝날 때 함께 지워진다
    return Path(d.name)


def picture(seed: int, w: int = 540, h: int = 960) -> np.ndarray:
    """무늬 있는 배경 위에 상자 하나 (제품처럼 눈에 띄는 것)."""
    rng = np.random.default_rng(seed)
    small = rng.integers(60, 170, (h // 24, w // 24, 3), np.uint8)
    im = cv2.GaussianBlur(cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC), (0, 0), 3)
    x, y = int(w * rng.uniform(0.3, 0.7)), int(h * rng.uniform(0.35, 0.6))
    color = tuple(int(c) for c in rng.integers(120, 255, 3))
    cv2.rectangle(im, (x - w // 6, y - h // 9), (x + w // 6, y + h // 9), color, -1)
    cv2.rectangle(im, (x - w // 6, y - h // 9), (x + w // 6, y + h // 9), (20, 20, 20), 6)
    cv2.putText(im, f"N{seed}", (x - w // 8, y + h // 40), cv2.FONT_HERSHEY_DUPLEX, w / 300, (20, 20, 20), 4, cv2.LINE_AA)
    return im


def clip(name: str, seed: int, seconds: float = 4.0, *, black: tuple[float, float] | None = None, sound: np.ndarray | None = None,
         w: int = 540, h: int = 960) -> Path:
    """천천히 옆으로 움직이는 영상. black = (시작, 끝) 초 동안 검은 화면."""
    out = folder() / name
    if out.exists():
        return out
    big = picture(seed, w * 5 // 4, h * 5 // 4)
    n = int(seconds * FPS)
    frames = np.empty((n, h, w, 3), np.uint8)
    for i in range(n):
        x, y = (big.shape[1] - w) * i / n, (big.shape[0] - h) * (0.3 + 0.4 * i / n)
        frames[i] = cv2.warpAffine(big, np.float32([[1, 0, -x], [0, 1, -y]]), (w, h), flags=cv2.INTER_LINEAR)
        if black and black[0] <= i / FPS < black[1]:
            frames[i] = 0
    if sound is None:
        t = np.arange(int(seconds * 48000)) / 48000
        sound = (0.02 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    wav = out.with_suffix(".wav")
    encode(np.asarray(sound, np.float32), wav)
    ff.run(["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "pipe:0", "-i", str(wav), "-c:v", "libx264",
            "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)], input=frames.tobytes())
    return out


def photo(name: str, seed: int, w: int = 900, h: int = 1200) -> Path:
    out = folder() / name
    if not out.exists():
        out.write_bytes(cv2.imencode(".jpg", picture(seed, w, h))[1].tobytes())
    return out


def beat_music(seconds: float = 20.0, bpm: float = 120.0) -> Path:
    """박자가 뚜렷한 음악 (킥 + 하이햇 + 화음)."""
    out = folder() / f"beat_{seconds:g}_{bpm:g}.wav"
    if out.exists():
        return out
    sr = 48000
    t = np.arange(int(seconds * sr)) / sr
    x = 0.06 * sum(np.sin(2 * np.pi * f * t) for f in (220.0, 277.2, 329.6))
    step = 60.0 / bpm
    rng = np.random.default_rng(1)
    for k in range(int(seconds / step)):
        i = int(k * step * sr)
        e = np.arange(min(len(t) - i, sr // 5)) / sr
        x[i: i + len(e)] += (0.9 if k % 4 == 0 else 0.6) * np.sin(2 * np.pi * (50 + 60 * np.exp(-e * 40)) * e) * np.exp(-e * 18)
        j = i + int(step / 2 * sr)
        n = min(len(t) - j, sr // 25)
        if n > 0:
            x[j: j + n] += 0.12 * rng.standard_normal(n) * np.exp(-np.arange(n) / sr * 120)
    encode((x / np.abs(x).max() * 0.8).astype(np.float32), out)
    return out


def quiet(*_a, **_k) -> None:
    """기록을 화면에 찍지 않는다."""
