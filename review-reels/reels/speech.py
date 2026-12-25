"""말하는 영상 듣기: 받아쓰기 → 단어 시각 바로잡기 → 문장으로 묶기 → 군말·되풀이 찾기.

편집자가 컷편집할 때 귀로 하는 일을 옮겼다.
- 말이 시작되고 끝나는 진짜 순간은 받아쓰기가 아니라 소리 크기로 찾는다 (받아쓰기 시각은 쉼을 다음 단어에 붙인다).
- "음…", "어…" 같은 군말, 같은 말을 처음부터 다시 한 부분(앞의 것), 말이 아닌 짧은 소리를 표시한다.
- 지운 이유를 모두 남긴다. edit.json 에서 되살릴 수 있다.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .audio import decode, frame_db, noise_stats, speech_mask, tidy_track
from .config import ensure_dir
from .media import Media
from .phrase import _load_kiwi

HOP = 0.01
FILLER = re.compile(r"^(음+|으+음+|어+|에+|흠+|엄+|아+음+|어+음+)$")
# 원래 뜻이 있는 말이라, 뒤에 길게 뜸을 들일 때만 군말로 본다
HESITATE = re.compile(r"^(그+|저+|저기|뭐|막|이제|약간|그니까|그러니까|인제|뭐지|뭐랄까)$")
# 다시 찍겠다는 말
AGAIN = re.compile(r"^(아+)?(다시|다시요|다시할게요|다시갈게요|다시해볼게요|다시하겠습니다|잠깐만|잠깐만요|잠시만요|엔지|ng|컷)$", re.I)
# Whisper 가 조용한 곳이나 음악에서 지어내는 말
MADE_UP = re.compile(r"(시청해\s?주셔서|구독과?\s?좋아요|다음\s?영상에서|자막\s?(제공|by)|한글\s?자막|MBC\s?뉴스|KBS\s?뉴스|"
                     r"이\s?영상은|감사합니다\.?$)")


@dataclass
class Word:
    text: str
    start: float
    end: float
    drop: str = ""                 # 빼는 이유 (비어 있으면 남김)


@dataclass
class Sentence:
    media: int
    words: list[Word] = field(default_factory=list)
    keep: bool = True
    why: str = ""

    @property
    def kept(self) -> list[Word]:
        return [w for w in self.words if not w.drop] if self.keep else []

    @property
    def start(self) -> float:
        return self.words[0].start if self.words else 0.0

    @property
    def end(self) -> float:
        return self.words[-1].end if self.words else 0.0

    @property
    def text(self) -> str:
        return " ".join(w.text for w in (self.kept or self.words))


@dataclass
class Listening:
    """영상 하나를 들은 결과."""
    media: int
    track: Path                    # 다듬은 소리 (길이는 원본과 같음)
    duration: float
    voiced: np.ndarray             # 10ms 마다 소리가 나는지
    db: np.ndarray
    sentences: list[Sentence] = field(default_factory=list)
    source: str = "whisper"        # whisper | pause(받아쓰기 없이 쉼만) | none(말이 없음)
    talk: float = 0.0              # 사람이 말하는 시간(초). 노래·소음은 뺀 값
    note: dict = field(default_factory=dict)

    @property
    def speech(self) -> float:
        """말한 시간(초)."""
        return sum(w.end - w.start for s in self.sentences for w in s.words)


def _norm(s: str) -> str:
    return re.sub(r"[^\w]", "", s).lower()


def runs_of(mask: np.ndarray, value: bool = True) -> list[tuple[int, int]]:
    m = (np.asarray(mask, bool) == value).astype(np.int8)
    e = np.flatnonzero(np.diff(np.concatenate([[0], m, [0]])))
    return [(int(a), int(b)) for a, b in zip(e[::2], e[1::2])]


# ---------------------------------------------------------------- 소리로 되풀이 찾기

FEAT = 0.025                       # 목소리 특징을 재는 간격(초)


def _voice_features(x: np.ndarray, sr: int = 16000) -> np.ndarray:
    """목소리의 '모양'(MFCC 와 그 변화). 크기나 높낮이가 조금 달라도 같은 말이면 비슷하다."""
    hop, n = int(sr * FEAT), 640
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    v = np.lib.stride_tricks.sliding_window_view(np.asarray(x, np.float32), n)[::hop]
    power = np.abs(np.fft.rfft(v * np.hanning(n).astype(np.float32), axis=1)) ** 2
    f = np.fft.rfftfreq(n, 1 / sr)
    mel = lambda h: 2595 * np.log10(1 + h / 700)  # noqa: E731
    e = 700 * (10 ** (np.linspace(mel(80), mel(7600), 28) / 2595) - 1)
    bank = np.stack([np.clip(np.minimum((f - e[i]) / (e[i + 1] - e[i]), (e[i + 2] - f) / (e[i + 2] - e[i + 1])), 0, None)
                     for i in range(26)])
    log = np.log(power @ bank.T + 1e-7)
    dct = np.cos(np.pi / 26 * (np.arange(26) + 0.5)[None] * np.arange(1, 14)[:, None])
    return (log @ dct.T).astype(np.float32)


def _same_start(a: np.ndarray, b: np.ndarray, least: int, slack: int = 6) -> tuple[float, int, int]:
    """a 의 끝부분이 b 의 앞부분과 같은 말인지 (시간축을 늘였다 줄이며 비교).

    돌려주는 값 = (다른 정도 0~1, a 에서 시작한 칸, b 에서 끝난 칸)."""
    a = a / (np.linalg.norm(a, axis=1, keepdims=True) + 1e-6)
    b = b / (np.linalg.norm(b, axis=1, keepdims=True) + 1e-6)
    c = 1 - a @ b.T
    n, m = c.shape
    big = 1e6
    D, L, S = np.full((n, m), big), np.ones((n, m)), np.zeros((n, m), int)
    ii = np.arange(m)
    for i in range(n):
        cost, leng, orig = np.full((4, m), big), np.ones((4, m)), np.zeros((4, m), int)
        cost[0, 0], orig[0, 0] = c[i, 0], i                       # 여기서 시작
        if i >= 1:
            cost[1, 1:], leng[1, 1:], orig[1, 1:] = D[i - 1, :-1] + c[i, 1:], L[i - 1, :-1] + 1, S[i - 1, :-1]
            cost[2, 2:] = D[i - 1, :-2] + c[i, 1:-1] + c[i, 2:]
            leng[2, 2:], orig[2, 2:] = L[i - 1, :-2] + 2, S[i - 1, :-2]
        if i >= 2:
            cost[3, 1:] = D[i - 2, :-1] + c[i - 1, 1:] + c[i, 1:]
            leng[3, 1:], orig[3, 1:] = L[i - 2, :-1] + 2, S[i - 2, :-1]
        k = np.argmin(cost / leng, axis=0)
        D[i], L[i], S[i] = cost[k, ii], leng[k, ii], orig[k, ii]
    best = (9.0, 0, 0)
    for i in range(max(0, n - 1 - slack), n):                     # 말끝이 잘렸을 수 있어 끝은 조금 봐준다
        la, lb = i - S[i] + 1, ii + 1
        ok = (np.minimum(la, lb) >= least) & (D[i] < big)
        if ok.any():
            v = np.where(ok, D[i] / L[i], 9.0)
            j = int(np.argmin(v))
            if v[j] < best[0]:
                best = (float(v[j]), int(S[i, j]), j + 1)
    return best


def echoes(x: np.ndarray, voiced: np.ndarray, sr: int = 16000) -> list[tuple[float, float, float, float]]:
    """멈칫한 뒤 같은 말을 처음부터 다시 한 곳. [(앞 시작, 앞 끝, 뒤 시작, 뒤에서 같은 말이 끝나는 곳)].

    받아쓰기는 되풀이한 말을 한 번만 적고 넘어가기도 해서, 글자가 아니라 소리로 찾는다."""
    from bisect import bisect_right

    joined = voiced.copy()
    for a, b in runs_of(voiced, False):
        if b - a < 0.26 / HOP and a > 0 and b < len(voiced):
            joined[a:b] = True
    talk = [(a * HOP, b * HOP) for a, b in runs_of(joined, True) if (b - a) * HOP > 0.12]
    if len(talk) < 2:
        return []
    F = _voice_features(x, sr)
    on = voiced[np.minimum((np.arange(len(F)) * FEAT / HOP + 2).astype(int), len(voiced) - 1)]
    if on.sum() < 20:
        return []
    F = (F - F[on].mean(0)) / (F[on].std(0) + 1e-6)
    F = np.hstack([F, 1.5 * np.gradient(F, axis=0)])
    at = np.flatnonzero(on)                                       # 소리가 나는 칸만 비교한다

    def part(t0: float, t1: float) -> np.ndarray:
        return at[(at * FEAT >= t0 - 0.02) & (at * FEAT < t1)]

    out: list[tuple[float, float, float, float]] = []
    ends = [b for _, b in talk]
    for k in range(len(talk) - 1):
        end = talk[k][1]
        first = max(0, bisect_right(ends, end - 7.0))
        for nxt in (k + 1, k + 2):                                # 사이에 "아", "다시" 같은 짧은 말이 끼기도 한다
            if nxt >= len(talk) or (nxt == k + 2 and talk[k + 1][1] - talk[k + 1][0] > 0.75):
                break
            start = talk[nxt][0]
            if start - end > 12:
                break
            A, B = part(max(talk[first][0], end - 7.0), end), part(start, start + 8.5)
            if len(A) < 12 or len(B) < 12:
                continue
            d, i, j = _same_start(F[A], F[B], 14)
            size = min(len(A) - i, j) * FEAT
            # 같은 말은 0.18~0.37, 다른 말은 0.40 이상이었다 (짧을수록 우연히 닮기 쉬워 더 엄하게)
            if d < (0.385 if size >= 1.0 else 0.35 if size >= 0.6 else 0.28):
                a0 = float(A[i] * FEAT)
                near = [p for p, _ in talk[first: k + 1] if abs(p - a0) < 0.22]   # 말 덩어리 첫머리에 붙인다
                out.append((near[0] if near else a0, end, start, float(B[j - 1] * FEAT + FEAT)))
                break
    return out


# ---------------------------------------------------------------- 받아쓰기

def _transcript(path: Path, audio: np.ndarray, mute: list[tuple[float, float]], prompt: str, cache: Path | None, log,
                terms: str = "") -> list[dict]:
    """받아쓰기. mute = 소리로 찾은 '다시 말한 곳'의 앞부분. 조용하게 만들고 들려줘야 뒤의 말을 빠짐없이 적는다."""
    from .align import model_name, transcribe

    st = Path(path).stat()
    key = f"{Path(path).name}-{st.st_size}-{model_name(True)}-{prompt[:80]}-{terms[:200]}-" + ",".join(f"{a:.2f}:{b:.2f}" for a, b in mute)
    if cache and cache.exists():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            if d.get("key") == key:
                return d["segments"]
        except (ValueError, KeyError):
            pass
    x = np.array(audio, np.float32)
    for a, b in mute:
        x[int(a * 16000): int(b * 16000)] = 0.0
    segs = transcribe(x, prompt, accurate=True, log=log, terms=terms)
    if cache:
        cache.write_text(json.dumps({"key": key, "segments": segs}, ensure_ascii=False), encoding="utf-8")
    return segs


def _syllables(text: str) -> float:
    """읽는 데 걸리는 길이의 어림값 (한글 한 글자 = 1, 영어·숫자는 따로)."""
    t = _norm(text)
    ko = len(re.findall(r"[가-힣]", t))
    num = len(re.findall(r"\d", t))
    return max(1.0, ko + num * 1.6 + (len(t) - ko - num) * 0.45)


_VOWEL = {"ㅔ": "ㅐ", "ㅖ": "ㅐ", "ㅒ": "ㅐ", "ㅙ": "ㅚ", "ㅞ": "ㅚ"}                       # 소리가 같은 모음
_FINAL = {**dict.fromkeys("ㄲㅋㄳ", "ㄱ"), **dict.fromkeys("ㅅㅆㅈㅊㅌㅎ", "ㄷ"), **dict.fromkeys("ㅍㅄ", "ㅂ")}   # 소리가 같은 받침
_JOSA = re.compile(r"(은|는|이|가|을|를|의|에|에서|에게|에겐|께|께서|한테|와|과|랑|이랑|하고|도|만|로|으로|라고|이라고|라는|이라는|라면|이라면|란|이란|"
                   r"야|아|이야|이고|이며|이나|보다|부터|까지|처럼|같은|님|씨|입니다|이에요|예요|이죠|죠|인데|이지|지)?[.,!?…~]*")


def _sound(text: str) -> str:
    """글자를 소리로 풀어 쓴다. '신웅'과 '시눙', '지혜'와 '지해'는 같은 소리가 된다."""
    out = []
    for c in re.sub(r"[^\w]", "", text).lower():
        if "가" <= c <= "힣":
            k = ord(c) - 0xAC00
            first, vowel, last = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"[k // 588], "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"[k % 588 // 28], k % 28
            out.append(("" if first == "ㅇ" else first) + _VOWEL.get(vowel, vowel))
            if last:
                j = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"[last]
                out.append(_FINAL.get(j, j))
        else:
            out.append(c)
    return "".join(out)


def _apart(a: str, b: str) -> int:
    """두 소리가 몇 군데 다른지 (편집 거리)."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def respell(words: list[Word], names: list[str]) -> int:
    """미리 알려 준 이름·상품명과 소리가 거의 같은 말을 그 표기로 바꾼다. 바꾼 곳의 수를 돌려준다.

    '시눙상회에' → '신웅상회에', '박서현' → '박서연'. 두 글자 이름은 소리가 똑같을 때만 바꾼다."""
    done = 0
    every = sorted({" ".join(n.split()) for n in names if n.strip()}, key=len, reverse=True)
    known = {n.replace(" ", "") for n in every}
    for name in every:
        flat = name.replace(" ", "")
        if len(flat) < 2:
            continue
        want = _sound(flat)
        slack = 0 if len(flat) < 3 else max(1, len(want) // 6)
        i = 0
        while i < len(words):
            best = None
            joined = ""
            for n in range(1, min(3 if len(flat) > 2 else 1, len(words) - i) + 1):     # 여러 낱말로 쪼개 들었을 수도 있다
                joined += words[i + n - 1].text
                if len(joined) > len(flat) + 6:
                    break
                for k in range(max(2, len(flat) - 1), min(len(joined), len(flat) + 1) + 1):
                    if not _JOSA.fullmatch(joined[k:]) or (n > 1 and k <= len(joined) - len(words[i + n - 1].text)):
                        continue
                    if joined[:k] != flat and joined[:k] in known:         # 목록에 있는 다른 이름
                        continue
                    d = _apart(_sound(joined[:k]), want)
                    if d <= slack and (best is None or (d, -n) < (best[0], -best[1])):
                        best = (d, n, joined[k:])
            if best is None:
                i += 1
                continue
            _, n, rest = best
            group, parts = words[i: i + n], name.split(" ")
            if [w.text for w in group] != [*parts[:-1], parts[-1] + rest]:
                a, b, total, at = group[0].start, group[-1].end, len(flat), 0
                new = []
                for p in parts:
                    new.append(Word(p, a + (b - a) * at / total, a + (b - a) * (at + len(p)) / total))
                    at += len(p)
                new[-1].text += rest
                words[i: i + n] = new
                done += 1
                n = len(new)
            i += n
    return done


def fix_times(words: list[Word], voiced: np.ndarray) -> list[Word]:
    """받아쓰기 단어 경계를 실제 소리에 맞춘다.

    받아쓰기 시각은 쉼을 옆 단어에 붙이곤 한다. 경계마다 '원래 자리'와 '가까운 쉼'을 후보로 두고,
    글자 수에 비해 너무 짧거나 길지 않고 단어 한가운데에 쉼이 남지 않는 조합을 고른다 (동적 계획법)."""
    if not words:
        return []
    quiet = [(a * HOP, b * HOP) for a, b in runs_of(voiced, False) if (b - a) * HOP >= 0.14]
    cum = np.concatenate([[0], np.cumsum(voiced)]) * HOP
    loud = lambda a, b: float(np.interp(b / HOP, np.arange(len(cum)), cum) - np.interp(a / HOP, np.arange(len(cum)), cum))  # noqa: E731
    n = len(words)
    syl = [_syllables(w.text) for w in words]
    rate = float(np.clip(loud(words[0].start - 0.2, words[-1].end + 0.2) / sum(syl), 0.09, 0.30))
    raw = [words[0].start - 0.3, *((words[i].end + words[i + 1].start) / 2 if words[i + 1].start - words[i].end < 0.6 else words[i].end
                                   for i in range(n - 1)), words[-1].end + 0.3]
    # 후보: (앞 단어가 끝나는 시각, 뒤 단어가 시작하는 시각, 원래 자리에서 옮긴 값)
    cands: list[list[tuple[float, float, float]]] = []
    for i, t in enumerate(raw):
        c = [(t + k, t + k, abs(k)) for k in (0.0, -0.12, 0.12, -0.24, 0.24)] if 0 < i < n else []
        lo, hi = (words[i - 1].start - 0.1 if i else -1.0), (words[i].end + 0.1 if i < n else 1e9)
        for a, b in quiet:
            if b > max(lo, t - 0.8) and a < min(hi, t + 0.8):
                d = 0.0 if a - 0.05 <= t <= b + 0.05 else min(abs(t - a), abs(t - b))
                c.append((max(a, 0.0), b, d))
        if not c:
            c = [(max(0.0, t + (0.3 if i == 0 else -0.3)),) * 2 + (0.0,)]
        cands.append(c)
    core = [(w.start, w.end) if loud(w.start, w.end) > 0.03 else (0.0, 0.0) for w in words]
    INF = 1e18
    cost = [[(c[2] / 0.35) ** 2 * 0.5 for c in cands[0]]]
    back: list[list[int]] = []
    for i in range(1, n + 1):
        row, bk = [], []
        want = syl[i - 1] * rate
        for (e, _, d) in cands[i]:
            best, arg = INF, 0
            for k, (_, s, _) in enumerate(cands[i - 1]):
                if e - s < 0.04:
                    continue
                v = loud(s, e)
                c = cost[-1][k] + ((v - want) / (0.45 * want + 0.10)) ** 2 * 0.6 + (4.0 if v < 0.03 else 0.0)
                c += 5.0 * max(0.0, (e - s) - v - 0.10)   # 단어 안에 남은 쉼
                a, b = core[i - 1]                        # 받아쓰기가 이 단어로 들은 소리를 놓치지 않게
                if b > a:
                    c += 0.9 * (1 - loud(max(s, a), max(max(s, a), min(e, b))) / max(0.02, loud(a, b))) ** 2
                if c < best:
                    best, arg = c, k
            row.append(best + (d / 0.35) ** 2 * 0.5)
            bk.append(arg)
        if min(row) >= INF:                               # 맞는 조합이 없으면 원래 시각을 쓴다
            row, bk = [cost[-1][0]] * len(row), [0] * len(row)
        cost.append(row)
        back.append(bk)
    k = int(np.argmin(cost[-1]))
    pick = [k]
    for bk in reversed(back):
        k = bk[k]
        pick.append(k)
    pick = pick[::-1]
    out = []
    for i, w in enumerate(words):
        s, e = cands[i][pick[i]][1], cands[i + 1][pick[i + 1]][0]
        if e - s < 0.04:
            s, e = w.start, max(w.end, w.start + 0.04)
        out.append(Word(w.text, float(s), float(e), w.drop))
    for x, y in zip(out, out[1:]):                        # 순서 정리
        y.start = max(y.start, x.start + 0.02)
        x.end = min(x.end, max(x.start + 0.02, y.start))
        y.end = max(y.end, y.start + 0.02)
    return out


def split_sentences(words: list[Word]) -> list[list[Word]]:
    """단어들을 문장으로. 문장 부호 + 끝맺는 어미(형태소 분석) + 긴 쉼."""
    if not words:
        return []
    ends = set()
    text, pos = "", []
    for w in words:
        text += (" " if text else "") + w.text
        pos.append(len(text))
    k = _load_kiwi()
    if k is not None:
        try:
            for s in k.split_into_sents(text):
                i = int(np.searchsorted(pos, s.end))
                ends.add(min(i, len(words) - 1))
        except Exception:
            k = None
    for i, w in enumerate(words):
        gap = words[i + 1].start - w.end if i + 1 < len(words) else 9.0
        if re.search(r"[.!?…]['\"”’)]*$", w.text) or gap >= 1.0:
            ends.add(i)
        elif k is None and gap >= 0.25 and re.search(r"(요|죠|다|까|네|지|군|구나)$", _norm(w.text)):
            ends.add(i)
        elif gap < 0.02 and i in ends and not re.search(r"(요|죠|다|까|네|지|군|나|자|라)[.!?…]*$", w.text):
            ends.discard(i)                               # 숨도 안 쉬고 이어진 말은 한 문장
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        if i in ends or i == len(words) - 1:
            out.append(cur)
            cur = []
    return out


# ---------------------------------------------------------------- 군말 · 되풀이

def _alike(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def _reduplication(w: str) -> bool:
    """원래 두 번 말하는 말 (빨리 빨리, 진짜 진짜, 하나 하나)."""
    k = _load_kiwi()
    if k is None:
        return len(w) <= 2
    t = k.tokenize(w)
    return bool(t) and t[-1].tag in ("MAG", "IC", "NR", "SN", "MM", "XR")


def mark_extras(sents: list[Sentence], voiced: np.ndarray, fillers: bool = True, retakes: bool = True) -> dict:
    """빼도 되는 말에 이유를 적는다. 돌려주는 값 = 종류별 개수."""
    words = [w for s in sents for w in s.words]
    count = {"군말": 0, "다시 말함": 0}
    n = len(words)

    def gap(i: int) -> float:                              # i번 단어 뒤 쉼
        return words[i + 1].start - words[i].end if i + 1 < n else 9.0

    if fillers:
        for i, w in enumerate(words):
            t = _norm(w.text)
            before = gap(i - 1) if i else 9.0
            if FILLER.match(t) and (before >= 0.06 or gap(i) >= 0.06):
                w.drop = "군말"
            elif HESITATE.match(t) and gap(i) >= 0.30 and before >= 0.10:
                w.drop = "군말"
            elif AGAIN.match(t) and before >= 0.25 and gap(i) >= 0.25:
                w.drop = "다시 말함"
        count["군말"] = sum(w.drop == "군말" for w in words)
    if retakes:
        # 쉼으로 나뉜 말 덩어리마다: 뒤에 같은 말로 다시 시작하면 앞의 것을 뺀다
        live = [i for i in range(n) if not words[i].drop]
        for p, i in enumerate(live[:-1]):
            j = live[p + 1]
            if words[j].start - words[i].end < 0.22:       # 다시 말하기 전에는 멈칫한다
                continue
            tail = [_norm(words[k].text) for k in live[max(0, p - 24): p + 1]]
            head = [_norm(words[k].text) for k in live[p + 1: p + 34]]
            hit, top = 0, 0.0
            for m in range(1, len(tail) + 1):
                a = "".join(tail[-m:])
                if len(a) < 2 or _alike(tail[-m], head[0]) < 0.6:   # 첫 단어부터 같아야 '다시 시작'
                    continue
                for q in {m, m - 1, m + 1}:
                    if 0 < q <= len(head):
                        r = _alike(a, "".join(head[:q]))
                        if r >= (0.80 if m > 2 else 0.90) and r + 0.01 * m > top:
                            hit, top = m, r + 0.01 * m
            if hit == 1 and (len(tail[-1]) < 2 or _reduplication(tail[-1])):
                hit = 0
            if hit:
                for k in live[p + 1 - hit: p + 1]:
                    words[k].drop = "다시 말함"
        # 쉼 없이 더듬은 말: "제가 제가", "이거를 이거를"
        live = [i for i in range(n) if not words[i].drop]
        for i, j in zip(live, live[1:]):
            a, b = _norm(words[i].text), _norm(words[j].text)
            if a == b and len(a) >= 2 and not _reduplication(a):
                words[i].drop = "다시 말함"
        dropped = sum(w.end - w.start for w in words if w.drop == "다시 말함")
        if dropped > 0.55 * max(0.1, sum(w.end - w.start for w in words)):   # 반복되는 노래 등: 잘못 본 것
            for w in words:
                if w.drop == "다시 말함":
                    w.drop = ""
        count["다시 말함"] = sum(1 for s in sents if any(w.drop == "다시 말함" for w in s.words))
    for s in sents:
        if s.words and all(w.drop for w in s.words):
            s.keep, s.why = False, s.words[0].drop
    return count


# ---------------------------------------------------------------- 전체

def _pause_sentences(voiced: np.ndarray, media: int, least: float = 0.45) -> list[Sentence]:
    """받아쓰기를 못 할 때: 쉼으로 나눈 말 덩어리를 문장 대신 쓴다."""
    joined = voiced.copy()
    for a, b in runs_of(voiced, False):
        if (b - a) * HOP < least and a > 0 and b < len(voiced):
            joined[a:b] = True
    return [Sentence(media, [Word("", a * HOP, b * HOP)]) for a, b in runs_of(joined, True) if (b - a) * HOP > 0.25]


def listen(m: Media, work: Path, *, prompt: str = "", names: list[str] | None = None, denoise: str = "auto", fillers: bool = True,
           retakes: bool = True, text: bool = True, force: bool = False, log=print) -> Listening:
    """영상 하나의 말을 듣고 문장으로 나눈다. text=False 면 받아쓰기 없이 쉼만, force=True 면 말이 없어 보여도 끝까지 듣는다.

    names = 영상에 나오는 이름·상품명. 받아쓰기의 힌트로 쓰고, 비슷하게 잘못 들은 말을 이 표기로 고친다."""
    work = ensure_dir(Path(work))
    track = work / f"track_{m.index:02d}.wav"
    note = tidy_track(m.path, track, denoise)
    x = decode(track, 16000, 1)
    db = frame_db(x, 16000, HOP)
    voiced = np.asarray(speech_mask(db, HOP), bool)
    floor, peak = noise_stats(db)
    if peak < -50 or peak - floor < 6:                     # 사실상 무음이거나 계속 같은 소리
        voiced[:] = peak >= -50
    dur = len(x) / 16000
    out = Listening(m.index, track, dur, voiced, db, note=note, talk=talk_seconds(x, voiced))
    if out.talk < 0.6 and not force:
        out.source = "none"
        return out
    from .align import whisper_available

    words: list[Word] = []
    twice = echoes(x, voiced) if retakes and voiced.any() else []
    if sum(b0 - a0 for a0, b0, *_ in twice) > 0.45 * max(0.1, float(voiced.sum()) * HOP):
        twice = []                                         # 노래처럼 되풀이가 원래 내용인 소리
    early = [(a0, b1) for a0, _, b1, _ in twice]           # 앞에 말한 것 ~ 다시 시작하기 직전
    if text and peak > -50 and whisper_available():
        try:
            for seg in _transcript(m.path, decode(m.path, 16000, 1), early, prompt, work / f"transcript_{m.index:02d}.json", log,
                                   ", ".join(names or [])):
                i, j = int(seg["start"] / HOP), max(int(seg["start"] / HOP) + 1, int(seg["end"] / HOP))
                sounding = float(voiced[i:j].mean()) if len(voiced[i:j]) else 0.0
                odd = seg.get("no_speech", 0) > 0.6 and seg.get("logprob", 0) < -0.7
                if sounding < 0.12 or odd or (MADE_UP.search(seg["text"]) and (sounding < 0.35 or seg.get("no_speech", 0) > 0.4)):
                    continue                               # 조용한 곳에서 지어낸 말
                words += [Word(w, s, e) for s, e, w in seg["words"]]
            words.sort(key=lambda w: w.start)
        except Exception as e:
            log(f"⚠ 받아쓰기를 할 수 없어 쉼 기준으로만 나눕니다 ({e.__class__.__name__}: {str(e)[:120]})")
            words = []
    if words:
        heard = voiced.copy()
        for a, b in early:
            heard[int(a / HOP): int(b / HOP)] = False
        words = fix_times(words, heard)
        fixed = respell(words, names or [])
        if fixed:
            log(f"  이름 {fixed}곳을 알려 주신 표기로 바로잡았습니다")
        out.sentences = [Sentence(m.index, ws) for ws in split_sentences(words)]
        out.note.update(mark_extras(out.sentences, voiced, fillers, retakes))
        for a0, a1, b0, b1 in twice:                       # 뺀 말도 적어 둔다 (edit.json 에서 되살릴 수 있게)
            same = [w for w in words if w.start >= b0 - 0.05 and (w.start + w.end) / 2 < b1]
            k = (a1 - a0) / max(0.1, b1 - b0)
            ws = [Word(w.text, a0 + (w.start - b0) * k, min(a1, a0 + (w.end - b0) * k), "다시 말함") for w in same]
            out.sentences.append(Sentence(m.index, ws or [Word("(다시 말한 부분)", a0, a1, "다시 말함")], False, "다시 말함"))
        out.sentences.sort(key=lambda s: s.start)
        out.note["다시 말함"] += len(twice)
    else:
        out.source = "pause"
        out.sentences = [s for s in _pause_sentences(voiced, m.index)
                         if not any(s.start >= a - 0.05 and s.end <= b + 0.05 for a, b in early)]
    return out


def talk_seconds(x: np.ndarray, voiced: np.ndarray | None = None) -> float:
    """사람이 '말하는' 시간(초). 노래·음악·생활 소음은 세지 않는다.

    faster-whisper 에 들어 있는 말소리 감지기(Silero)를 쓴다. 40초에 0.5초쯤 걸린다."""
    top = float(np.abs(x).max()) if len(x) else 0.0
    if top < 1e-3:
        return 0.0
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        got = get_speech_timestamps(np.asarray(x, np.float32) * min(20.0, 0.5 / top),
                                    VadOptions(threshold=0.7, min_silence_duration_ms=300, speech_pad_ms=60))
        return sum(g["end"] - g["start"] for g in got) / 16000
    except Exception:                                      # 감지기가 없으면: 크고 작은 차이가 뚜렷한 소리만 말로 본다
        db = frame_db(x, 16000, HOP)
        floor, peak = noise_stats(db)
        v = np.asarray(speech_mask(db, HOP), bool) if voiced is None else voiced
        return float(v.sum()) * HOP if peak - floor > 28 and peak > -38 and 0.2 < v.mean() < 0.95 else 0.0


def is_talking(li: Listening) -> bool:
    """말하는 영상인지 (배경 잡담·노래·음악이 아니라)."""
    return li.talk >= max(1.5, 0.15 * li.duration) and bool(li.sentences)
