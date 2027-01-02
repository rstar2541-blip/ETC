"""한 호흡 내레이션: 대본 전체를 한 번에 읽게 한 뒤, 문장 사이 쉼만 자연스러운 길이로 다시 맞춘다.

장면마다 따로 만들면 매번 억양이 처음부터 다시 시작해서 뚝뚝 끊겨 들린다.
한 번에 읽으면 문장끼리 억양이 이어지지만 쉼이 0.8초로 길어서, 쉼 부분만 잘라 내용에 맞게 줄인다.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .audio import SR, decode, encode, frame_db

# 이야기의 방향이 바뀌는 말 → 앞에 조금 더 쉬고, 화면도 부드럽게 넘긴다
TURN = re.compile(r"^(다만|하지만|근데|그런데|반면|아쉬운|단점|단,|대신|그래도|그럼에도|한편|마지막으로|결론|총평|정리하면|한\s*줄\s*평|제 별점)")


@dataclass
class Line:
    """대본 한 장면의 음성 (전체 음성 안에서의 시각)."""
    start: float
    end: float
    words: list[tuple[float, float, str]] = field(default_factory=list)


@dataclass
class Take:
    audio: np.ndarray            # 모노 48kHz
    lines: list[Line]
    engine: str = "edge"

    @property
    def duration(self) -> float:
        return len(self.audio) / SR


def _norm(s: str) -> str:
    return re.sub(r"[^\w]", "", s).lower()


def split_words(words: list[tuple[float, float, str]], texts: list[str]) -> list[list[tuple[float, float, str]]] | None:
    """전체 단어 타이밍을 장면별로 나눈다. 받은 글자가 대본과 많이 다르면 None.

    숫자·기호를 읽는 방식이 달라 글자가 조금 어긋나도 되도록, 두 글을 맞대어 단어가 어느 장면 것인지 찾는다.
    """
    want = [_norm(t) for t in texts]
    script, got = "".join(want), "".join(_norm(w[2]) for w in words)
    if not script or not got or not all(want):
        return None
    owner = [k for k, t in enumerate(want) for _ in t]
    if got == script:
        at = list(range(len(got)))
    else:
        sm = difflib.SequenceMatcher(None, got, script, autojunk=False)
        blocks = [b for b in sm.get_matching_blocks() if b.size]
        if sum(b.size for b in blocks) < 0.85 * max(len(script), len(got)):
            return None
        xs = [x for b in blocks for x in (b.a, b.a + b.size - 1)]
        ys = [y for b in blocks for y in (b.b, b.b + b.size - 1)]
        at = np.interp(np.arange(len(got)), xs, ys).round().astype(int).tolist()
    out: list[list] = [[] for _ in texts]
    pos, last = 0, 0
    for w in words:
        n = len(_norm(w[2]))
        if n:
            mid = at[min(len(at) - 1, pos + n // 2)]
            last = max(last, owner[mid])                 # 순서가 거꾸로 가지 않게
            pos += n
        out[last].append(w)
    return out if all(out) else None


def quiet_point(db: np.ndarray, a: float, b: float, hop: float = 0.01) -> float:
    """a~b 초 사이에서 가장 조용한 순간 (자르거나 이어 붙이기 좋은 자리)."""
    i, j = int(a / hop), max(int(a / hop) + 1, int(b / hop))
    seg = db[i:j]
    if len(seg) == 0:
        return (a + b) / 2
    sm = np.convolve(np.pad(seg, 2, mode="edge"), np.ones(5) / 5, mode="valid")
    lo = float(sm.min())
    near = np.flatnonzero(sm <= lo + 1.5)               # 비슷하게 조용하면 가운데를 고른다
    return (i + float(near[len(near) // 2]) + 0.5) * hop


def pause_after(text: str, next_text: str, gap: float, pace: float = 1.0) -> float:
    """문장 사이에 둘 쉼(초). 이어지는 말은 짧게, 이야기가 바뀌면 길게."""
    t = text.strip()
    if TURN.match(next_text.strip()):
        base = 0.42
    elif re.search(r"[?!…]$", t):
        base = 0.32
    elif re.search(r"[,:;]$", t) or gap < 0.40:          # 쉼표로 이어지는 문장
        base = 0.20
    else:
        base = 0.28
    return max(0.08, base * pace)


def retime(audio: np.ndarray, words: list[tuple[float, float, str]], gaps: list[float | None],
           lead: float, tail: float) -> tuple[np.ndarray, list[tuple[float, float, str]]]:
    """단어 사이 쉼을 원하는 길이로. gaps[i] = i번 단어와 다음 단어 사이의 새 길이 (None = 그대로).

    말소리는 건드리지 않고 조용한 부분만 빼거나 넣는다. 이음매는 12ms 로 겹쳐 '틱' 소리를 막는다.
    """
    db = frame_db(audio, SR)
    x = audio.astype(np.float32)
    cut: list[tuple[float, float]] = []                  # (여기까지, 여기부터) 원본 초
    first = max(0.0, words[0][0] - lead)
    segs, a = [], first
    for i, g in enumerate(gaps):
        e, s = words[i][1], words[i + 1][0]
        if g is None or s - e < 0.06:
            continue
        # 말끝의 여운(받침·숨)을 남기려고 실제 소리가 잦아든 곳을 기준으로 한다
        th = max(float(np.percentile(db, 5)) + 10, float(np.percentile(db, 95)) - 42)
        k = int(e / 0.01)
        while k < int(s / 0.01) - 2 and k < len(db) and db[k] > th:
            k += 1
        e2 = min(s - 0.04, max(e, k * 0.01))
        real = s - e2
        if real <= g + 0.02:
            continue
        keep = g
        p = e2 + keep * 0.55
        q = s - keep * 0.45
        cut.append((p, q))
        segs.append((a, p))
        a = q
    last = min(len(x) / SR, words[-1][1] + tail)
    segs.append((a, last))
    fade = int(0.012 * SR)
    ramp = np.linspace(0, 1, fade, dtype=np.float32)
    out = np.zeros(0, np.float32)
    shift: list[tuple[float, float]] = []                # (원본 시작, 새 시작)
    for a, b in segs:
        s = x[int(a * SR): int(b * SR)].copy()
        if len(out) and len(s) > fade and len(out) > fade:
            out[-fade:] = out[-fade:] * (1 - ramp) + s[:fade] * ramp
            shift.append((a, len(out) / SR - fade / SR))
            out = np.concatenate([out, s[fade:]])
        else:
            shift.append((a, len(out) / SR))
            out = np.concatenate([out, s])

    def mp(t: float) -> float:
        r = t - segs[0][0]
        for (a, _b), (o, n) in zip(segs, shift):
            if t >= a - 1e-6:
                r = n + (t - o)
        return max(0.0, r)

    return out, [(mp(s), mp(e), w) for s, e, w in words]


class Narrator:
    """대본 음성의 재료. build(pace, tempo) 로 쉼 길이와 빠르기를 바꿔 가며 다시 맞출 수 있다."""

    def __init__(self, texts: list[str], work: Path):
        self.texts, self.work = texts, work
        self.whole: tuple[np.ndarray, list, list] | None = None      # 한 번에 읽은 음성 (소리, 단어, 단어의 장면)
        self.clips: list[tuple[np.ndarray, list]] = []               # 장면별 음성
        self.engines: list[str] = []
        self.silent = False

    def build(self, pace: float = 1.0, tempo: float = 1.0) -> Take:
        if self.whole is not None:
            x, flat, owner = self.whole
            gaps: list[float | None] = []
            for i in range(len(flat) - 1):
                gap = flat[i + 1][0] - flat[i][1]
                if owner[i] != owner[i + 1]:
                    gaps.append(pause_after(self.texts[owner[i]], self.texts[owner[i + 1]], gap, pace))
                elif gap > 0.30:                         # 한 장면 안의 문장 사이
                    gaps.append(max(0.08, 0.26 * pace))
                else:
                    gaps.append(None)
            y, new = retime(x, flat, gaps, lead=0.04, tail=0.22)
            lines = []
            for k in range(len(self.texts)):
                ws = [w for w, o in zip(new, owner) if o == k]
                lines.append(Line(ws[0][0], ws[-1][1], ws))
            take = Take(polish(y), lines, "edge")
        else:
            take = join_lines(self.clips, self.texts, pace, self.engines[0] if self.engines else "none")
        return speed_up(take, tempo, self.work)


def _one_take(texts: list[str], voice: str, rate: int, work: Path, log=print):
    """edge-tts 로 대본 전체를 한 번에. 실패하거나 글자가 어긋나면 None (장면별 방식으로 넘어감).

    같은 대본·목소리·빠르기면 전에 받은 음성을 그대로 쓴다 (초안과 본편의 컷 자리가 달라지지 않게)."""
    raw, note = work / "take.mp3", work / "take.json"
    joined = " ".join(t if re.search(r"[.!?…,~]$", t) else t + "." for t in (t.strip() for t in texts))
    words = None
    try:
        old = json.loads(note.read_text(encoding="utf-8"))
        if old["say"] == [voice, rate, joined] and raw.stat().st_size:
            words = [(float(a), float(b), str(w)) for a, b, w in old["words"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if words is None:
        from .tts import _edge_one

        err = None
        for _ in range(2):                               # 잠깐 끊긴 것이면 한 번 더
            try:
                words = asyncio.run(_edge_one(joined, voice, rate, raw))
                break
            except ImportError:
                return None
            except Exception as e:
                err = e
        else:
            log(f"한 번에 읽기 실패({err.__class__.__name__}) → 장면별로 만듭니다.")
            return None
        note.write_text(json.dumps({"say": [voice, rate, joined], "words": words}, ensure_ascii=False), encoding="utf-8")
    per = split_words(words, texts)
    if per is None:
        log("한 번에 읽은 음성이 대본과 글자가 달라 장면별로 만듭니다.")
        return None
    return decode(raw, SR, 1), [w for ws in per for w in ws], [k for k, ws in enumerate(per) for _ in ws]


def record(texts: list[str], captions: list[str], work: Path, voice: str, rate: int, engine: str = "auto",
           voice_dir=None, voice_clean: str = "auto", align: str = "auto", log=print) -> Narrator:
    """음성 재료 만들기. texts = 읽을 문장, captions = 화면 자막 문장 (다를 수 있음).

    외부 음성 파일이 없으면 대본 전체를 한 호흡으로 읽고, 안 되면 장면별로 만들어 자연스러운 쉼으로 잇는다.
    """
    from .align import align_speech, energy_words
    from .tts import find_voice_files, synthesize_all

    work.mkdir(parents=True, exist_ok=True)
    nar = Narrator(texts, work)
    if engine in ("auto", "edge") and not find_voice_files(voice_dir, len(texts)):
        nar.whole = _one_take(texts, voice, rate, work, log)
        if nar.whole is not None:
            nar.engines = ["edge"]
            log(f"내레이션: 문장 {len(texts)}개를 한 호흡으로 읽었습니다 (억양이 이어짐)")
            return nar
    speeches = synthesize_all(texts, work, voice, rate, engine, log, voice_dir=voice_dir, voice_clean=voice_clean)
    used: dict[str, int] = {}
    for text, cap, sp in zip(texts, captions, speeches):
        if sp.path is None:                              # 음성을 못 만든 장면: 자막만 (글자 수에 비례한 시간)
            nar.clips.append((np.zeros(int(sp.duration * SR), np.float32), []))
            used["글자 수 비례"] = used.get("글자 수 비례", 0) + 1
            continue
        words, how = sp.words, "TTS 단어 타이밍"
        if not words and align != "off":
            words, m = align_speech(sp.path, text, sp.duration, align, log=log)
            how = {"whisper": "Whisper", "energy": "음성 구간"}.get(m, "글자 수 비례")
            if text != cap and m == "energy":
                words = energy_words(sp.path, cap)       # 읽는 말과 자막이 다르면 자막 글자를 바로 놓는다
        elif not words:
            how = "글자 수 비례"
        used[how] = used.get(how, 0) + 1
        x = decode(sp.path, SR, 1)
        if sp.engine == "edge" and words:                # 앞뒤에 붙은 무음을 뺀다
            a, b = max(0.0, words[0][0] - 0.03), min(len(x) / SR, words[-1][1] + 0.16)
            x = polish(x[int(a * SR): int(b * SR)])
            words = [(s - a, e - a, w) for s, e, w in words]
        nar.clips.append((x, words))
    log("자막 타이밍: " + " · ".join(f"{k} {v}개" for k, v in used.items()))
    nar.engines = sorted({s.engine for s in speeches})
    nar.silent = all(s.path is None for s in speeches)
    return nar


def polish(x: np.ndarray) -> np.ndarray:
    """AI 음성 다듬기: 낮은 웅웅거림을 빼고, 말소리 크기 차이를 살짝 줄여 폰 스피커에서도 또렷하게."""
    from . import ff

    raw = np.ascontiguousarray(x, np.float32).tobytes()
    af = ("highpass=f=75,equalizer=f=220:t=q:w=1.0:g=-1.5,equalizer=f=3200:t=q:w=1.1:g=1.8,"
          "acompressor=threshold=-22dB:ratio=2.2:attack=12:release=160:knee=6:makeup=1")
    got = ff.run(["-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0", "-af", af, "-f", "f32le",
                  "-ar", str(SR), "-ac", "1", "pipe:1"], capture=True, input=raw)
    y = np.frombuffer(got, np.float32)
    return y[: len(x)].copy() if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))


def join_lines(clips: list[tuple[np.ndarray, list[tuple[float, float, str]]]], texts: list[str], pace: float,
               engine: str) -> Take:
    """장면별 음성(직접 녹음·외부 AI 음성)을 자연스러운 쉼으로 이어 붙인다."""
    out, lines = [np.zeros(0, np.float32)], []
    t = 0.0
    for k, (x, words) in enumerate(clips):
        x = np.asarray(x, np.float32).copy()
        f = min(len(x) // 2, int(0.008 * SR))
        if f:
            x[:f] *= np.linspace(0, 1, f, dtype=np.float32)
            x[-f:] *= np.linspace(1, 0, f, dtype=np.float32)
        d = len(x) / SR
        lines.append(Line(t, t + d, [(t + s, t + e, w) for s, e, w in words]))
        out.append(x)
        t += d
        if k + 1 < len(clips):
            gap = pause_after(texts[k], texts[k + 1], 1.0, pace)
            out.append(np.zeros(int(gap * SR), np.float32))
            t += int(gap * SR) / SR
    return Take(np.concatenate(out), lines, engine)


def speed_up(take: Take, tempo: float, work: Path) -> Take:
    """음높이는 그대로 두고 빠르게."""
    from . import ff

    if abs(tempo - 1) < 0.005:
        return take
    src, dst = work / "take_src.wav", work / "take_fast.wav"
    encode(take.audio, src)
    f = f"rubberband=tempo={tempo:.4f}:formant=preserved" if ff.has_filter("rubberband") else f"atempo={tempo:.4f}"
    ff.run(["-i", str(src), "-af", f, "-ac", "1", "-ar", str(SR), str(dst)])
    y = decode(dst, SR, 1)
    lines = [Line(ln.start / tempo, ln.end / tempo, [(s / tempo, e / tempo, w) for s, e, w in ln.words])
             for ln in take.lines]
    return Take(y, lines, take.engine)
