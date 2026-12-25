"""박자 찾기: 빠르기와 박자를 아는 곡을 만들어 자리를 맞게 찾는지 잰다."""

import unittest

import numpy as np

from . import material  # noqa: F401  (reels 를 찾을 수 있게)
from reels.music import _SR, analyze


def song(style: str, bpm: float, seconds: float = 24.0, start: float = 0.31) -> tuple[np.ndarray, float]:
    """(소리, 첫 박 시각). house 는 엇박 하이햇이 킥보다 화려해서 헷갈리기 쉬운 곡이다."""
    rng = np.random.default_rng(1)
    x = np.zeros(int(seconds * _SR))
    beat = 60 / bpm
    d = np.arange(int(0.25 * _SR)) / _SR

    def add(t: float, y: np.ndarray) -> None:
        i = int(t * _SR)
        n = min(len(y), len(x) - i)
        if n > 0:
            x[i: i + n] += y[:n]

    def note(f: float, length: float, loud: float) -> np.ndarray:
        t = np.arange(int(length * _SR)) / _SR
        return loud * sum(np.sin(2 * np.pi * f * h * t) / h for h in (1, 2, 3)) * np.exp(-t * 2.2) * np.minimum(1, t * 400)

    kick = 0.8 * np.sin(2 * np.pi * (50 * d + 2 * (1 - np.exp(-d * 30)))) * np.exp(-d * 14)
    noise = lambda loud, fast: loud * np.diff(rng.standard_normal(len(d) + 1)) * np.exp(-d * fast)  # noqa: E731
    for k in range(int((seconds - start) / beat)):
        t, b = start + k * beat, k % 4
        root = (220.0, 174.6, 261.6, 196.0)[(k // 4) % 4]
        if style == "house" or b in (0, 2):
            add(t, kick)
        if b in (1, 3):
            add(t, noise(0.2 if style == "house" else 0.4, 22))
        add(t + beat / 2, noise(0.32, 18) if style == "house" else noise(0.1, 70))
        if style == "house":
            add(t + beat / 2, note(root / 2, beat / 2, 0.12))
        if b == 0:
            for h in (1, 1.26, 1.5):
                add(t, note(root * h, 4 * beat, 0.05))
    return (x / np.abs(x).max() * 0.8).astype(np.float32), start


class Beats(unittest.TestCase):
    def test_beat_and_bar_positions(self):
        for style in ("pop", "house"):
            for bpm in (92, 104, 118, 128):
                with self.subTest(style=style, bpm=bpm):
                    x, start = song(style, bpm)
                    b = analyze(x)
                    self.assertAlmostEqual(b.bpm, bpm, delta=1.0)
                    off = lambda at, step: float(np.median(np.abs(((at - start) / step + 0.5) % 1 - 0.5))) * step  # noqa: E731
                    self.assertLess(off(b.beats, 60 / bpm), 0.03)
                    self.assertLess(off(b.bars, 240 / bpm), 0.03)
                    self.assertGreater(b.confidence, 0.3)


if __name__ == "__main__":
    unittest.main()
