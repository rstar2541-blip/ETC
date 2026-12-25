"""음성 다듬기: 잡음 제거 → 긴 무음 줄이기 → 음량 맞추기 (이 순서가 중요: 잡음을 먼저 빼야 레벨이 정확하다).

직접 녹음한 내레이션이나 Higgsfield·ElevenLabs 같은 외부 음성 파일에 쓴다.
ffmpeg 버전마다 silenceremove 동작이 달라서, 무음 줄이기는 numpy 로 직접 한다.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np

from . import ff

SR = 48000


def decode(path: Path, sr: int = SR, channels: int = 1) -> np.ndarray:
    raw = ff.run(["-i", str(path), "-vn", "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "pipe:1"],
                 capture=True)
    x = np.frombuffer(raw, np.float32)
    return x.reshape(-1, channels) if channels > 1 else x


def encode(x: np.ndarray, out: Path, sr: int = SR) -> None:
    ch = 1 if x.ndim == 1 else x.shape[1]
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(ch),
         "-i", "pipe:0", "-ac", "2", str(out)],
        input=np.ascontiguousarray(x, np.float32).tobytes(), stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise ff.FFmpegError(proc.stderr.decode("utf-8", "replace")[-400:])


def frame_db(x: np.ndarray, sr: int, hop: float = 0.01) -> np.ndarray:
    """10ms 단위 음량(dBFS)."""
    mono = x if x.ndim == 1 else x.mean(axis=1)
    n = max(1, int(sr * hop))
    k = len(mono) // n
    if k == 0:
        return np.full(1, -120.0)
    rms = np.sqrt(np.mean(mono[: k * n].reshape(k, n) ** 2, axis=1))
    return 20 * np.log10(rms + 1e-9)


def noise_stats(db: np.ndarray) -> tuple[float, float]:
    """(잡음 바닥, 말소리 최고) dB. 조용한 10% 구간 = 잡음, 시끄러운 3% = 말소리."""
    return float(np.percentile(db, 10)), float(np.percentile(db, 97))


def speech_mask(db: np.ndarray, hop: float = 0.01, min_gap: float = 0.08, min_blip: float = 0.05) -> np.ndarray:
    """말하는 10ms 칸 True. 짧은 틈(받침·숨)은 메우고, 아주 짧은 잡음은 지운다."""
    floor, peak = noise_stats(db)
    thr = max(floor + 8.0, peak - 32.0)
    m = db > thr

    def runs(mask: np.ndarray, value: bool):
        out, i, n = [], 0, len(mask)
        while i < n:
            if mask[i] == value:
                j = i
                while j < n and mask[j] == value:
                    j += 1
                out.append((i, j))
                i = j
            else:
                i += 1
        return out

    for a, b in runs(m, False):
        if a > 0 and b < len(m) and (b - a) * hop < min_gap:
            m[a:b] = True
    for a, b in runs(m, True):
        if (b - a) * hop < min_blip:
            m[a:b] = False
    return m


def shorten_silences(x: np.ndarray, sr: int, max_gap: float = 0.3, hop: float = 0.01) -> tuple[np.ndarray, float]:
    """문장 중간의 max_gap 초보다 긴 무음을 max_gap 으로 줄인다. 줄인 시간(초)도 돌려준다.

    쉼의 가운데를 잘라 내고, 이음매마다 5ms 페이드를 넣어 '틱' 소리를 막는다.
    """
    db = frame_db(x, sr, hop)
    m = speech_mask(db, hop)
    n = int(sr * hop)
    half = int(sr * max_gap / 2)
    cuts = []
    i, total = 0, len(m)
    while i < total:
        if m[i]:
            i += 1
            continue
        j = i
        while j < total and not m[j]:
            j += 1
        if i > 0 and j < total and (j - i) * hop > max_gap:  # 앞뒤가 말소리인 긴 쉼만
            cuts.append((i * n + half, j * n - half))
        i = j
    if not cuts:
        return x, 0.0
    fade = int(sr * 0.005)
    pieces, prev = [], 0
    for a, b in cuts + [(len(x), len(x))]:
        seg = x[prev:a].copy()
        if prev > 0 and len(seg) > fade:  # 이음매 뒤쪽: 페이드 인
            seg[:fade] *= np.linspace(0, 1, fade)
        if a < len(x) and len(seg) > fade:  # 이음매 앞쪽: 페이드 아웃
            seg[-fade:] *= np.linspace(1, 0, fade)
        pieces.append(seg)
        prev = b
    removed = sum(b - a for a, b in cuts) / sr
    return np.concatenate(pieces), removed


def loudness(path: Path) -> float | None:
    """통합 음량(LUFS). 측정 실패면 None."""
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                           "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr.decode("utf-8", "replace"))
    try:
        v = float(json.loads(m.group())["input_i"]) if m else None
    except (ValueError, KeyError):
        return None
    return v if v is not None and v > -70 else None


def clean_voice(src: Path, out: Path, mode: str = "auto", target_lufs: float = -16.0, log=print) -> dict:
    """외부 음성 정리. mode: auto(잡음이 있을 때만 잡음 제거) | on(항상) | off(앞뒤 무음만 자름).

    돌려주는 값: {"duration", "denoised", "shortened"(초), "gain"(dB)}
    """
    tmp = out.with_suffix(".pre.wav")
    x = decode(src, SR, 1)
    db = frame_db(x, SR)
    floor, peak = noise_stats(db)
    denoise = mode == "on" or (mode == "auto" and floor > -66 and peak - floor < 58)
    filt = []
    if denoise:
        nf = max(-80.0, min(-25.0, floor))
        filt += ["highpass=f=70", f"afftdn=nr=14:nf={nf:.0f}:tn=1"]
    # 앞뒤 무음 자르기 (기존 동작과 같음)
    trim = ("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.06,areverse,"
            "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.06,areverse")
    filt.append(trim)
    ff.run(["-i", str(src), "-af", ",".join(filt) + f",aresample={SR}", "-ac", "1", str(tmp)])
    if ff.duration_of(tmp) < 0.2:  # 전부 무음으로 잘렸으면 원본 그대로
        ff.run(["-i", str(src), "-af", f"aresample={SR}", "-ac", "1", str(tmp)])

    shortened, gain = 0.0, 0.0
    y = decode(tmp, SR, 1)
    if mode != "off":
        y, shortened = shorten_silences(y, SR, 0.3)
    encode(y, out)
    if mode != "off":
        lu = loudness(out)
        if lu is not None and abs(lu - target_lufs) > 0.5:
            gain = max(-12.0, min(15.0, target_lufs - lu))
            ff.run(["-i", str(out), "-af", f"volume={gain:.2f}dB,alimiter=limit=0.89:level=disabled",
                    "-ac", "2", str(tmp)])
            tmp.replace(out)
    tmp.unlink(missing_ok=True)
    return {"duration": ff.duration_of(out), "denoised": denoise, "shortened": round(shortened, 2),
            "gain": round(gain, 1), "noise_floor": round(floor, 1)}


def _lag(x: np.ndarray, y: np.ndarray, most: int = 6000) -> int:
    """y 가 x 보다 몇 샘플 늦은지 (0~most). 가장 소리가 큰 10초로 잰다."""
    n = min(len(x), len(y), SR * 10)
    if n < SR // 4:
        return 0
    e = np.convolve(np.abs(x[:: SR // 10]), np.ones(max(1, n // (SR // 10))), mode="valid")
    a = min(int(np.argmax(e)) * (SR // 10), min(len(x), len(y)) - n) if len(e) else 0
    c = np.fft.irfft(np.fft.rfft(x[a:a + n], 2 * n).conj() * np.fft.rfft(y[a:a + n], 2 * n))[:most]
    k = int(np.argmax(c))
    return k if c[k] > 0 else 0


def tidy_track(src: Path, out: Path, mode: str = "auto") -> dict:
    """말하는 영상의 소리를 길이 그대로 다듬는다: 저음 울림 빼기 → 잡음 줄이기(있을 때만) → 크고 작은 차이 줄이기.

    화면과 맞아야 하므로 한 샘플도 밀리지 않게 원본 길이로 맞춘다."""
    x = decode(src, SR, 1)
    db = frame_db(x, SR)
    floor, peak = noise_stats(db)
    denoise = mode == "on" or (mode == "auto" and floor > -62 and 8 < peak - floor < 52)
    got = ff.loudness(x, SR) if len(x) > SR // 2 else None
    gain = float(np.clip(-18.0 - got[0], -12, 24)) if got else 0.0
    af = ["highpass=f=75"]
    if denoise:
        af.append(f"afftdn=nr={12 if peak - floor > 30 else 9}:nf={max(-80.0, min(-25.0, floor)):.0f}:tn=1")
    af.append(f"volume={gain:.2f}dB")
    af.append("acompressor=threshold=-20dB:ratio=2:attack=8:release=140:knee=6")
    pad = np.concatenate([np.asarray(x, np.float32), np.zeros(8192, np.float32)])
    raw = ff.run(["-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0", "-af", ",".join(af), "-f", "f32le", "-ar", str(SR),
                  "-ac", "1", "pipe:1"], capture=True, input=pad.tobytes())
    y = np.frombuffer(raw, np.float32)
    y = y[_lag(x, y):]                                   # 잡음 제거 필터가 늦춘 만큼(약 25ms) 되돌린다
    y = y[: len(x)] if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))
    encode(y, out)
    return {"denoised": denoise, "noise_floor": round(floor, 1), "gain": round(gain, 1)}
