"""소리 섞기: 목소리 · 원본 소리 · 배경음악 → 인스타 기준 음량(-14 LUFS).

- 배경음악은 말이 시작되기 '전에' 미리 작아지고, 말 사이 짧은 쉼에서는 그대로 있다가,
  말이 끝난 뒤 천천히 돌아온다 (펌프질하듯 출렁이지 않게).
- 음악에 맞춘 몽타주에 몇 컷만 현장 소리(웃음·말)를 얹으면, 그동안만 음악이 물러난다 (내레이션이 함께 있어도).
- 전체 음량은 재서 한 번에 올리거나 내린다. 튀는 순간만 리미터가 잡는다.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import ff
from .audio import SR, encode, frame_db, speech_mask
from .music import Beats, fit_music
from .timeline import Clip, Timeline

TARGET = -14.0
PEAK = -1.5
VOICE_LUFS = -16.0


def db(x: float) -> float:
    return 10 ** (x / 20)


def _load(c: Clip, stereo: bool) -> np.ndarray:
    ch = 2 if stereo else 1
    args = []
    if c.src_in > 0:
        args += ["-ss", f"{c.src_in:.4f}"]
    if c.length > 0:
        args += ["-t", f"{c.length:.4f}"]
    raw = ff.run([*args, "-i", str(c.path), "-vn", "-ac", str(ch), "-ar", str(SR), "-f", "f32le", "pipe:1"], capture=True)
    return np.frombuffer(raw, np.float32).reshape(-1, ch).copy()


def _fade(x: np.ndarray, fi: float, fo: float) -> np.ndarray:
    n = len(x)
    a, b = min(n // 2, int(fi * SR)), min(n // 2, int(fo * SR))
    if a > 0:
        x[:a] *= np.sin(np.linspace(0, np.pi / 2, a, dtype=np.float32))[:, None]
    if b > 0:
        x[-b:] *= np.cos(np.linspace(0, np.pi / 2, b, dtype=np.float32))[:, None]
    return x


def _bus(clips: list[Clip], n: int, stereo: bool) -> np.ndarray | None:
    if not clips:
        return None
    out = np.zeros((n, 2), np.float32)
    for c, x in zip(clips, ff.parallel(lambda c: _load(c, stereo), clips, workers=4)):
        x = _fade(x, c.fade_in, c.fade_out) * c.volume
        a = int(round(c.at * SR))
        if a < 0:
            x, a = x[-a:], 0
        k = min(len(x), n - a)
        if k > 0:
            out[a: a + k] += x[:k]
    return out


def duck_curve(voice: np.ndarray, depth_db: float, ahead: float = 0.18, hold: float = 0.35,
               bridge: float = 0.8) -> np.ndarray:
    """말소리에 맞춘 배경음 크기 곡선 (샘플마다). 1 = 그대로, db(depth) = 말하는 동안."""
    hop = 0.01
    d = frame_db(voice, SR, hop)
    if float(np.percentile(d, 97)) < -55:
        return np.ones(len(voice), np.float32)
    m = speech_mask(d, hop).astype(bool)
    n = len(m)
    on = np.zeros(n + 1, int)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], m.view(np.int8), [0]])))
    runs = [[int(a), int(b)] for a, b in zip(edges[::2], edges[1::2])]
    merged: list[list[int]] = []
    for a, b in runs:
        a, b = a - int(ahead / hop), b + int(hold / hop)
        if merged and a - merged[-1][1] < int(bridge / hop):
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        on[max(0, a): min(n, b)] = 1
    cur = on[:n].astype(np.float64)
    att, rel = 0.10, 0.30                                # 부드러운 시작 / 더 느린 회복
    from .vision import gaussian_smooth

    fast, slow = gaussian_smooth(cur, att / hop), gaussian_smooth(cur, rel / hop)
    cur = np.maximum(fast, slow) if n > 3 else cur
    g = 10 ** (depth_db * np.clip(cur, 0, 1) / 20)
    t = np.arange(len(voice)) / SR / hop
    return np.interp(t, np.arange(n) + 0.5, g).astype(np.float32)


def soften(x: np.ndarray, lufs: float) -> np.ndarray:
    """두드리는 소리처럼 잠깐씩 크게 튀는 현장음: 부드럽게 눌러 두어야 전체를 키울 때 찌그러지지 않는다."""
    af = f"volume={-20 - lufs:.2f}dB,acompressor=threshold=-26dB:ratio=2.5:attack=4:release=140:knee=6:detection=peak"
    raw = ff.run(["-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "pipe:0", "-af", af, "-f", "f32le", "-ar", str(SR), "-ac", "2", "pipe:1"],
                 capture=True, input=np.ascontiguousarray(x, np.float32).tobytes())
    y = np.frombuffer(raw, np.float32).reshape(-1, 2)
    return y[: len(x)] if len(y) >= len(x) else np.pad(y, ((0, len(x) - len(y)), (0, 0)))


def master(x: np.ndarray, target: float = TARGET, peak: float = PEAK) -> tuple[np.ndarray, dict]:
    """재고 → 곧게 올리고 → 튀는 곳만 누르기. 다시 재서 맞춘다."""
    got = ff.loudness(x, SR)
    if got is None:
        return x, {"lufs": None, "peak": None}
    if got[1] - got[0] > 20:
        x = soften(x, got[0])
        got = ff.loudness(x, SR) or got
    gain = target - got[0]
    y, res = x, got
    for _ in range(5):
        af = (f"volume={gain:.3f}dB,aresample=192000,alimiter=limit={db(peak - 0.2):.4f}:attack=3:release=80:"
              f"level=disabled,aresample={SR}")
        raw = ff.run(["-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "pipe:0", "-af", af, "-f", "f32le",
                      "-ar", str(SR), "-ac", "2", "pipe:1"], capture=True, input=np.ascontiguousarray(x, np.float32).tobytes())
        y = np.frombuffer(raw, np.float32).reshape(-1, 2)
        y = y[: len(x)] if len(y) >= len(x) else np.pad(y, ((0, len(x) - len(y)), (0, 0)))
        res = ff.loudness(y, SR) or res
        if abs(res[0] - target) < 0.3:
            break
        gain += np.clip(target - res[0], -3, 3)
    return y, {"lufs": round(res[0], 2), "peak": round(res[1], 2), "gain": round(float(gain), 2)}


def spotlight(clips: list[Clip], n: int, depth: float = -9.0) -> np.ndarray | None:
    """음악 위에 몇 컷만 현장 소리를 얹었을 때, 그동안만 음악을 줄이는 곡선 (샘플마다). 소리가 거의 계속 나오면 None."""
    from .vision import gaussian_smooth

    on = np.zeros(int(np.ceil(n / SR * 100)) + 1)
    for c in clips:
        on[max(0, int((c.at + c.fade_in / 2) * 100)): max(0, int((c.at + c.length - c.fade_out / 2) * 100))] = 1
    if not on.any() or on.mean() > 0.7:
        return None
    g = 10 ** (depth * gaussian_smooth(on, 10) / 20)
    return np.interp(np.arange(n) / SR * 100, np.arange(len(g)), g).astype(np.float32)


def thud(seconds: float = 0.42) -> np.ndarray:
    """도장 찍는 소리 '쿵': 낮게 떨어지는 북소리에 나무가 부딪는 짧은 소리."""
    t = np.arange(int(seconds * SR)) / SR
    low = np.sin(2 * np.pi * (52 * t + 62 * 0.035 * (1 - np.exp(-t / 0.035)))) * np.exp(-t / 0.085)
    knock = np.sin(2 * np.pi * 410 * t) * np.exp(-t / 0.012) + 0.6 * np.sin(2 * np.pi * 930 * t) * np.exp(-t / 0.007)
    x = 0.42 * low + 0.16 * knock
    return (x * np.minimum(1, t / 0.0015)).astype(np.float32)


def mix(tl: Timeline, out: Path, music_volume: float = 0.18, beats: Beats | None = None, log=print) -> dict:
    """타임라인의 소리를 섞어 wav 로. 돌려주는 값은 검수·리포트용."""
    n = int(round(tl.duration * SR))
    voice = _bus(tl.voice, n, False)
    nature = _bus(tl.sound, n, True)
    rep: dict = {}
    total = np.zeros((n, 2), np.float32)
    if voice is not None:
        got = ff.loudness(voice, SR)
        if got:
            voice *= db(float(np.clip(VOICE_LUFS - got[0], -15, 24)))
        total += voice
    ref = voice[:, 0] if voice is not None else None
    if nature is not None:
        if ref is not None:
            nature *= duck_curve(ref, -7.0)[:, None]
        total += nature
    if tl.music is not None and Path(tl.music.path).exists():
        if tl.scored:                                          # 영상에 맞춰 쓴 음악은 손대지 않는다
            b, start = Beats(), tl.music.src_in
            mus = _fade(_load(Clip(tl.music.path, 0.0, start, tl.duration), True), 0.01, 0.05)
        else:
            mus, b, start = fit_music(Path(tl.music.path), tl.duration, tl.cuts(), beats)
        mus = mus[:n] if len(mus) >= n else np.pad(mus, ((0, n - len(mus)), (0, 0)))
        got = ff.loudness(mus, SR)
        # 음원마다 원래 크기가 달라서 먼저 같은 크기로 맞춘 뒤 볼륨을 적용한다
        base = -14.0 - (got[0] if got else -14.0)
        rep["music"] = {"bpm": round(b.bpm, 1), "confidence": round(b.confidence, 2), "from": round(start, 2)}
        if ref is None and nature is None:
            mus *= db(base)
        elif ref is None:
            dip = spotlight(tl.sound, n)
            mus *= db(base) * (min(1.0, music_volume * 3.2) if dip is None else dip[:, None])
        else:
            mus *= db(base) * min(1.0, music_volume * 1.8)      # 말이 없을 때 크기
            mus *= duck_curve(ref, -7.5)[:, None]               # 말하는 동안 더 작게
            dip = spotlight(tl.sound, n, -4.0) if tl.mode == "montage" else None
            if dip is not None:                                 # 내레이션 사이에 현장 소리를 들려주는 동안에도
                mus *= dip[:, None]
        total += mus
    for b in tl.badges:
        if b.kind == "stamp":
            a, x = int(b.start * SR), thud()
            k = min(len(x), n - a)
            total[a: a + k] += x[:k, None]
    total = np.nan_to_num(total, copy=False)
    if len(total) and float(np.abs(total).max()) > 1e-5:
        total, info = master(total)
        rep.update(info)
    else:
        rep.update(lufs=None, peak=None)
    encode(total, out)
    return rep


def to_aac(wav: Path, out: Path) -> float | None:
    """AAC 로 압축한다. 압축하면서 순간 최고 음량이 -1 dBTP 를 넘으면 그만큼 눌러 다시 만든다 (올린 뒤 찢어지는 소리 방지)."""
    top = None
    x = None
    for n in range(3):
        ff.run(["-i", str(wav), "-c:a", "aac", "-b:a", "256k", str(out)])
        got = ff.loudness(out)
        if got is None:
            return None
        top = round(got[1], 2)
        if got[1] <= -1.0 or n == 2:
            break
        from .audio import decode

        x = decode(wav, SR, 2) if x is None else x
        limit = PEAK - (got[1] + 1.0) - 0.3 * (n + 1)
        encode(master(x, TARGET, limit)[0], wav)
    return top
