"""음악 읽기: 박자·마디를 찾아 컷을 박자에 맞추고, 배경음악을 영상 길이에 자연스럽게 맞춘다.

(librosa 없이 numpy 만으로. 방식: 소리가 새로 시작되는 순간의 세기 → 빠르기 추정 → 동적 계획법 박자 추적)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .audio import SR, decode

_SR = 22050
_HOP = 256
_FFT = 1024


@dataclass
class Beats:
    bpm: float = 0.0
    beats: np.ndarray = field(default_factory=lambda: np.zeros(0))   # 초
    bars: np.ndarray = field(default_factory=lambda: np.zeros(0))    # 마디 첫 박
    confidence: float = 0.0                                          # 0~1. 0.3 아래면 박자 없는 음악
    energy: np.ndarray = field(default_factory=lambda: np.zeros(0))  # 0.1초마다 음량 0~1
    duration: float = 0.0

    @property
    def period(self) -> float:
        return 60.0 / self.bpm if self.bpm else 0.0


def _mel(n: int = 40) -> np.ndarray:
    f = np.fft.rfftfreq(_FFT, 1 / _SR)
    m = lambda hz: 2595 * np.log10(1 + hz / 700)  # noqa: E731
    edges = 700 * (10 ** (np.linspace(m(30), m(10000), n + 2) / 2595) - 1)
    fb = np.zeros((n, len(f)), np.float32)
    for i in range(n):
        a, b, c = edges[i: i + 3]
        fb[i] = np.clip(np.minimum((f - a) / max(1e-6, b - a), (c - f) / max(1e-6, c - b)), 0, None)
        s = fb[i].sum()
        if s > 0:
            fb[i] /= s
        else:
            fb[i, int(np.argmin(np.abs(f - b)))] = 1
    return fb


def _spectra(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(시간 × 멜 밴드, 시간 × 음이름 12개)."""
    n = 1 + (len(x) - _FFT) // _HOP
    win = np.hanning(_FFT).astype(np.float32)
    f = np.fft.rfftfreq(_FFT, 1 / _SR)
    fb = _mel()
    tone = np.zeros((12, len(f)), np.float32)              # 화음이 바뀌는 곳을 찾는 데 쓴다
    ok = (f > 100) & (f < 2000)
    tone[np.round(12 * np.log2(f[ok] / 440.0)).astype(int) % 12, np.flatnonzero(ok)] = 1
    mel, chroma = np.empty((n, fb.shape[0]), np.float32), np.empty((n, 12), np.float32)
    view = np.lib.stride_tricks.sliding_window_view(x, _FFT)[::_HOP][:n]
    for a in range(0, n, 2048):                            # 긴 곡도 메모리를 조금만 쓰게 나눠서
        m = np.abs(np.fft.rfft(view[a: a + 2048] * win, axis=1)).astype(np.float32)
        mel[a: a + 2048], chroma[a: a + 2048] = m @ fb.T, m @ tone.T
    return mel, chroma


def _onsets(mel: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(전체, 저음, 가운데) 소리가 새로 시작되는 세기. 저음 = 킥·베이스, 가운데 = 스네어·박수."""
    def rise(v):
        return np.vstack([np.zeros((2, v.shape[1]), np.float32), np.maximum(0, v[2:] - v[:-2])])

    d = rise(np.log1p(mel * 100 / max(1e-6, float(np.percentile(mel, 99)))))
    deep = rise(np.sqrt(mel[:, :2])).mean(axis=1)          # 킥은 160Hz 아래에서 가장 크다 (로그로 재면 베이스 배음에 묻힌다)

    def clean(o):
        k = int(0.4 * _SR / _HOP)
        c = np.convolve(np.pad(o, (k, k), mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
        o = np.maximum(0, o - c)
        return o / (o.std() + 1e-9)

    return clean(d.mean(axis=1)), clean(deep) + 0.4 * clean(d[:, :6].mean(axis=1)), clean(d[:, 14:30].mean(axis=1))


def _tempo(on: np.ndarray, fr: float) -> tuple[float, float]:
    """(한 박의 프레임 수, 믿을 만한 정도). 두 박·한 마디·두 마디 간격으로도 되풀이되는 빠르기를 고른다."""
    m = min(len(on), int(90 * fr))
    o = on[:m] - on[:m].mean()
    far = min(m - 1, int(9.0 * fr))
    ac = np.fft.irfft(np.abs(np.fft.rfft(o, 2 * m)) ** 2)[: far + 1]
    ac = ac / (ac[0] + 1e-9) * (m / np.maximum(1, m - np.arange(far + 1)))     # 먼 간격은 겹치는 길이가 짧아 작게 나온다
    soft = np.convolve(ac, [0.25, 0.5, 0.25], mode="same")
    lo, hi = int(fr * 60 / 180), min(far, int(fr * 60 / 62))
    lags = np.arange(lo, hi + 1, 0.25)
    at = lambda lag: np.interp(lag, np.arange(len(soft)), soft, right=0.0)  # noqa: E731
    score, weight = np.zeros(len(lags)), np.zeros(len(lags))
    for k, w in ((1, 1.0), (2, 0.9), (4, 1.3), (8, 0.6)):
        inside = lags * k < len(soft) - 1
        score += np.where(inside, at(lags * k), 0) * w
        weight += inside * w
    score = score / np.maximum(weight, 1e-6)
    score = (score + 0.15) * np.exp(-0.5 * (np.log2((60 * fr / lags) / 112) / 0.75) ** 2)   # 사람이 편하게 느끼는 빠르기
    period = float(lags[int(np.argmax(score))])
    third = period * 2 / 3                                 # 세 반박을 한 박으로 센 경우 (킥과 엇박 하이햇이 번갈아 나올 때)
    if 60 * fr / third <= 185 and at(third) > 0.95 * at(period):
        period = float(third)
    near = soft[max(1, int(period) - 1): int(period) + 3].max()
    return period, float(np.clip(max(near, at(period * 4)) * 1.8, 0, 1))


def _track(on: np.ndarray, period: float) -> np.ndarray:
    """세기가 큰 곳을 지나면서 간격이 고르게 이어지는 박자 자리들 (Ellis 2007)."""
    w = max(1, int(period / 32))
    g = np.exp(-0.5 * (np.arange(-int(period), int(period) + 1) / max(1.0, w)) ** 2)
    loc = np.convolve(on, g, mode="same")
    n = len(loc)
    C, back = loc.copy(), -np.ones(n, int)
    r0, r1 = int(round(2 * period)), int(round(period / 2))
    tau = np.arange(-r0, -r1 + 1)
    cost = -90.0 * np.log(-tau / period) ** 2
    for t in range(r0, n):
        v = C[t + tau] + cost
        k = int(np.argmax(v))
        C[t] = loc[t] + v[k]
        back[t] = t + tau[k]
    t = int(np.argmax(C[-r0:])) + n - r0 if n > r0 else int(np.argmax(C))
    seq = []
    while t >= 0:
        seq.append(t)
        t = back[t]
    return np.array(seq[::-1], float)


def _around(o: np.ndarray, at: np.ndarray, r: int = 3) -> np.ndarray:
    """각 자리 앞뒤 r 프레임 안에서 가장 큰 값."""
    i = np.clip(np.round(at).astype(int)[:, None] + np.arange(-r, r + 1), 0, len(o) - 1)
    return o[i].max(axis=1)


def _on_beat(beats: np.ndarray, low: np.ndarray, mid: np.ndarray, period: float) -> np.ndarray:
    """엇박(하이햇)을 붙잡았으면 반 박자 옮긴다. 킥·베이스·스네어는 정박에 있다."""
    half = beats + period / 2
    power = lambda at: float(np.mean(_around(low, at)) + 0.35 * np.mean(_around(mid, at)))  # noqa: E731
    if power(half) <= 1.15 * power(beats):
        return beats
    out = np.concatenate([[beats[0] - period / 2], half])
    return out[(out >= 0) & (out < len(low))]


def _bars(beats: np.ndarray, low: np.ndarray, mid: np.ndarray, chroma: np.ndarray, period: float) -> np.ndarray:
    """마디 첫 박 고르기: 킥·베이스가 울리고, 화음이 바뀌고, 다음 박에 스네어가 나오는 자리."""
    if len(beats) < 8:
        return beats[:1]
    L, M = _around(low, beats), _around(mid, beats)
    change = np.zeros(len(beats))
    w = max(2, int(period * 1.9))
    for i, t in enumerate(beats.astype(int)):
        a, b = chroma[max(0, t - w): max(1, t - 2)].sum(axis=0), chroma[t + 3: t + 3 + w].sum(axis=0)
        na, nb = np.linalg.norm(a), np.linalg.norm(b)
        change[i] = 1 - float(a @ b) / (na * nb) if na > 1e-9 and nb > 1e-9 else 0.0
    each = lambda v: np.array([v[p::4].mean() for p in range(4)]) / (v.mean() + 1e-9)  # noqa: E731
    L4, M4, H4 = each(L), each(M), each(change)
    score = [L4[p] + 0.45 * L4[(p + 2) % 4] - 0.35 * (L4[(p + 1) % 4] + L4[(p + 3) % 4]) + 0.9 * H4[p]
             + 0.25 * (M4[(p + 1) % 4] + M4[(p + 3) % 4]) - 0.20 * M4[p] for p in range(4)]
    return beats[int(np.argmax(score)):: 4]


def analyze(path_or_audio, sr: int = _SR) -> Beats:
    x = path_or_audio if isinstance(path_or_audio, np.ndarray) else decode(Path(path_or_audio), _SR, 1)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < _SR * 2:
        return Beats(duration=len(x) / _SR)
    fr = _SR / _HOP
    mel, chroma = _spectra(np.asarray(x, np.float32))
    on, low, mid = _onsets(mel)
    mix = on + 0.6 * low
    period, conf = _tempo(mix, fr)
    beats = _track(mix, period)
    if len(beats) >= 4:
        beats = _on_beat(beats, low, mid, period)
    bars = _bars(beats, low, mid, chroma, period)
    off = _FFT / 2 / _SR
    k = int(0.1 * _SR)
    e = np.sqrt(np.mean(x[: len(x) // k * k].reshape(-1, k) ** 2, axis=1))
    e = np.clip(e / (np.percentile(e, 95) + 1e-9), 0, 1)
    return Beats(float(60 * fr / period), beats / fr + off, bars / fr + off, conf, e, len(x) / _SR)


def tonality(x: np.ndarray, sr: int = _SR) -> float:
    """길게 이어지면서 '바뀌는' 음이 얼마나 많은지. 노래·음악은 0.95 이상, 말은 0.7, 생활 소음은 0.9 아래.

    주파수마다 켜져 있는 가느다란 줄을 세되(Seyerlehner 2007), 환풍기·지글거림처럼 내내 같은 줄은 뺀다."""
    n, h = 2048, 512
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < n * 8:
        return 0.0
    v = np.lib.stride_tricks.sliding_window_view(np.asarray(x, np.float32), n)[::h]
    if len(v) > 6000:                                    # 긴 소리는 고르게 뽑아서
        keep = np.unique(np.linspace(0, len(v) // 60 - 1, 100).astype(int))
        v = np.concatenate([v[k * 60: k * 60 + 60] for k in keep])
    p = 20 * np.log10(np.abs(np.fft.rfft(v * np.hanning(n).astype(np.float32), axis=1))[:, :380] + 1e-5)
    k = 21
    c = np.cumsum(np.pad(np.pad(p, ((0, 0), (k // 2, k // 2)), mode="edge"), ((0, 0), (1, 0))), axis=1)
    on = ((p - (c[:, k:] - c[:, :-k]) / k) > 5) & (p > np.percentile(p, 20))
    always = on.mean(axis=0)
    out = []
    for a in range(0, max(1, len(on) - 59), 30):
        act = np.maximum(0, on[a:a + 60].mean(axis=0) - always)[8:]
        d = act - np.convolve(act, np.ones(9) / 9, mode="same")
        peak = (act[1:-1] >= act[:-2]) & (act[1:-1] >= act[2:])
        out.append(float(np.sort(d[1:-1][peak])[::-1][:5].sum()))
    return float(np.median(out))


def _start_point(b: Beats) -> float:
    """긴 도입부(작은 소리)는 건너뛰고 음악이 제대로 시작되는 마디부터."""
    if not len(b.energy):
        return 0.0
    loud = float(np.median(b.energy))
    first = next((i * 0.1 for i, v in enumerate(b.energy) if v > 0.02), 0.0)
    head = b.energy[int(first * 10): int(first * 10) + 60]
    if len(head) and float(head.mean()) >= 0.55 * loud:
        return max(0.0, first - 0.02)
    for t in b.bars:
        seg = b.energy[int(t * 10): int(t * 10) + 40]
        if t >= first and len(seg) and float(seg.mean()) >= 0.75 * loud:
            return float(max(0.0, t - 0.03))
    return max(0.0, first - 0.02)


def fit_music(path: Path, total: float, cuts: list[float] | None = None, b: Beats | None = None,
              fade_out: float = 1.6) -> tuple[np.ndarray, Beats, float]:
    """배경음악을 total 초에 맞춘 스테레오 48kHz. (소리, 박자 정보, 음악에서 시작한 시각)

    - 박자가 뚜렷하면 컷이 되도록 박자에 떨어지게 시작 위치를 반 박자 안에서 민다.
    - 모자라면 마디 경계에서 마디 경계로 되돌아가 이어 붙인다 (뚝 끊기지 않게).
    """
    x = decode(Path(path), SR, 2)
    b = b or analyze(Path(path))
    start = _start_point(b)
    if cuts and b.confidence >= 0.3 and len(b.beats) > 4:
        best = (-1.0, start)
        for d in np.arange(-b.period / 2, b.period / 2, 0.01):
            s = start + d
            if s < 0:
                continue
            rel = b.beats - s
            hit = sum(float(np.exp(-(np.abs(rel - c).min() / 0.05) ** 2)) for c in cuts)
            if hit > best[0] + 1e-6:
                best = (hit, s)
        start = best[1]
    need = int(total * SR)
    a = int(start * SR)
    body = x[a:]
    if len(body) < need and b.confidence >= 0.25 and len(b.bars) >= 3:
        bars = [t for t in b.bars if t > start + 0.5]
        end_bar = next((t for t in reversed(bars) if t < b.duration - 0.6), None)
        loop_bar = bars[0] if bars else None
        if end_bar and loop_bar and end_bar - loop_bar > 4:
            f = int(0.04 * SR)
            seg = x[a: int(end_bar * SR) + f]
            rep = x[int(loop_bar * SR): int(end_bar * SR) + f]
            r = np.linspace(0, 1, f, dtype=np.float32)[:, None]
            out = seg.copy()
            while len(out) < need:
                out[-f:] = out[-f:] * np.cos(r * np.pi / 2) + rep[:f] * np.sin(r * np.pi / 2)
                out = np.concatenate([out, rep[f:]])
            body = out
    if len(body) < need:                                 # 박자를 모르는 짧은 음악: 2초 겹쳐 반복
        f = min(2 * SR, len(body) // 3)
        r = np.linspace(0, 1, f, dtype=np.float32)[:, None]
        out, rep = body.copy(), body
        while len(out) < need and len(rep) > f * 2:
            out[-f:] = out[-f:] * np.cos(r * np.pi / 2) + rep[:f] * np.sin(r * np.pi / 2)
            out = np.concatenate([out, rep[f:]])
        body = out if len(out) >= need else np.pad(out, ((0, need - len(out)), (0, 0)))
    y = body[:need].copy()
    fi, fo = int(0.08 * SR), min(need // 2, int(fade_out * SR))
    y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
    y[-fo:] *= (np.clip(np.cos(np.linspace(0, np.pi / 2, fo, dtype=np.float32)), 0, 1) ** 1.5)[:, None]
    return y, b, float(start)
