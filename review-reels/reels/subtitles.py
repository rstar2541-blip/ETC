"""자막 만들기: 음성 단어 타이밍 → 짧은 덩어리 → ASS(스타일 자막) + SRT.

화면 배치 (1080x1920, 릴스 UI 를 피하는 안전 영역 기준)
- 상단 제목: 위에서 200px
- 강조 문구: 노란 박스, y≈1190
- 자막: y≈1330, 현재 읽는 단어 노란색 강조
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import H, W

YELLOW = "&H0000E6FF&"
WHITE = "&H00FFFFFF&"

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF️‍⭐⬆↔-⇿]"
)


# 줄바꿈 공백(NBSP 제외). 자막에서 끊기면 안 되는 말(예: 공식 제품명)은 단어 사이를 NBSP(\u00a0)로 붙인다.
_WS = re.compile(r"[^\S\u00a0]+")


def clean_text(s: str) -> str:
    """libass 는 컬러 이모지를 못 그리므로 화면 텍스트에서 제거."""
    s = _EMOJI.sub("", s or "")
    return _WS.sub(" ", s).strip()


def _norm(s: str) -> str:
    return re.sub(r"[^\w]", "", s).lower()


@dataclass
class Token:
    text: str
    start: float
    end: float


@dataclass
class Cue:
    tokens: list[Token] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.tokens[0].start

    @property
    def end(self) -> float:
        return self.tokens[-1].end

    @property
    def text(self) -> str:
        return " ".join(t.text for t in self.tokens).replace("\u00a0", " ")


def token_times(text: str, words: list[tuple[float, float, str]], duration: float) -> list[Token]:
    tokens = [t for t in _WS.split(clean_text(text)) if t]  # NBSP 로 붙인 말은 한 토큰(한 자막)으로
    if not tokens:
        return []
    spans, pos = [], 0
    for tok in tokens:
        n = len(_norm(tok))
        spans.append((pos, pos + n))
        pos += n
    total = pos
    if total == 0:
        step = duration / len(tokens)
        return [Token(t, i * step, (i + 1) * step) for i, t in enumerate(tokens)]

    joined = "".join(_norm(t) for t in tokens)
    known_idx, known_t = [], []
    cursor = 0
    for s, e, wtext in words or []:
        nw = _norm(wtext)
        if not nw:
            continue
        at = joined.find(nw, cursor)
        if at < 0 or at - cursor > 12:
            continue
        known_idx += [at, at + len(nw)]
        known_t += [s, e]
        cursor = at + len(nw)

    if len(known_idx) >= 2:
        if known_idx[0] != 0:
            known_idx.insert(0, 0)
            known_t.insert(0, max(0.0, known_t[0] - 0.05 * known_idx[1]))
        if known_idx[-1] != total:
            known_idx.append(total)
            known_t.append(max(known_t[-1], duration - 0.05))
        # 동일 위치 중복 제거 (interp 는 증가하는 x 필요)
        xs, ys = [], []
        for x, y in zip(known_idx, known_t):
            if xs and x <= xs[-1]:
                ys[-1] = max(ys[-1], y) if x == xs[-1] else ys[-1]
                continue
            xs.append(x)
            ys.append(max(y, ys[-1]) if ys else y)
        char_t = np.interp(np.arange(total + 1), xs, ys)
    else:
        lead, tail = 0.05, 0.12
        char_t = np.linspace(lead, max(lead + 0.1, duration - tail), total + 1)

    return [Token(tok, float(char_t[a]), float(char_t[b])) for tok, (a, b) in zip(tokens, spans)]


def make_cues(tokens: list[Token], max_chars: int = 12, max_words: int = 4) -> list[Cue]:
    cues: list[Cue] = []
    cur = Cue()

    def nchars(ts):
        return sum(len(t.text) for t in ts)

    for tok in tokens:
        if cur.tokens and (nchars(cur.tokens) + len(tok.text) > max_chars or len(cur.tokens) >= max_words):
            cues.append(cur)
            cur = Cue()
        cur.tokens.append(tok)
        if re.search(r"[.!?…~,]$", tok.text):
            cues.append(cur)
            cur = Cue()
    if cur.tokens:
        cues.append(cur)
    return cues


# ---------------------------------------------------------------- ASS 출력

def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc(s: str) -> str:
    return s.replace("\\", "＼").replace("{", "(").replace("}", ")").replace("\u00a0", " ")


def wrap_title(title: str, limit: int = 14) -> str:
    # 대본에서 줄을 직접 나눴으면(제목 안의 줄바꿈 또는 " / ") 그대로 따른다 - 브랜드명이 갈라지지 않게
    for sep in ("\n", " / "):
        if sep in (title or ""):
            parts = [clean_text(p) for p in title.split(sep) if clean_text(p)]
            return "\\N".join(_esc(p) for p in parts[:2])
    title = clean_text(title)
    if len(title) <= limit or " " not in title:
        return _esc(title)
    mid = len(title) / 2
    spaces = [i for i, c in enumerate(title) if c == " "]
    cut = min(spaces, key=lambda i: abs(i - mid))
    return _esc(title[:cut]) + "\\N" + _esc(title[cut + 1:])


@dataclass
class SceneSubs:
    start: float          # 장면 시작 (타임라인 초)
    end: float            # 장면 끝
    voice_at: float       # 음성 시작 시점 (타임라인 초)
    tokens: list[Token]   # 음성 기준 상대 시간
    emphasis: str = ""


def write_ass(path: Path, font_family: str, title: str, scenes: list[SceneSubs], total: float,
              style: str = "highlight", show_title: bool = True) -> list[Cue]:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font_family},88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,7,3,5,90,90,0,1
Style: Title,{font_family},68,&H00FFFFFF,&H00FFFFFF,&H40000000,&H40000000,-1,0,0,0,100,100,0,0,3,22,0,8,90,90,190,1
Style: Emph,{font_family},80,&H00141414,&H00141414,&H0000E6FF,&H0000E6FF,-1,0,0,0,100,100,0,0,3,22,0,2,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    all_cues: list[Cue] = []

    if show_title and clean_text(title):
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(total)},Title,,0,0,0,,{{\\fad(250,0)}}{wrap_title(title)}")

    for sc in scenes:
        if sc.emphasis and clean_text(sc.emphasis):
            text = _esc(clean_text(sc.emphasis))
            anim = "\\fad(120,120)\\fscx70\\fscy70\\t(0,160,\\fscx100\\fscy100)"
            lines.append(
                f"Dialogue: 1,{_ts(sc.start + 0.15)},{_ts(sc.end - 0.05)},Emph,,0,0,0,,"
                f"{{\\pos({W // 2},1195){anim}}}{text}"
            )
        if style == "off" or not sc.tokens:
            continue
        shifted = [Token(t.text, t.start + sc.voice_at, t.end + sc.voice_at) for t in sc.tokens]
        cues = make_cues(shifted)
        for ci, cue in enumerate(cues):
            c_start = cue.start
            c_end = cues[ci + 1].start if ci + 1 < len(cues) else min(sc.end - 0.02, cue.end + 0.35)
            c_end = max(c_end, c_start + 0.25)
            pos = f"\\pos({W // 2},1335)"
            pop = "\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)"
            if style == "plain":
                lines.append(f"Dialogue: 0,{_ts(c_start)},{_ts(c_end)},Sub,,0,0,0,,{{{pos}{pop}}}{_esc(cue.text)}")
            else:
                for wi, tok in enumerate(cue.tokens):
                    w_start = c_start if wi == 0 else tok.start
                    w_end = cue.tokens[wi + 1].start if wi + 1 < len(cue.tokens) else c_end
                    if w_end - w_start < 0.02:
                        continue
                    parts = []
                    for wj, other in enumerate(cue.tokens):
                        color = YELLOW if wj == wi else WHITE
                        parts.append(f"{{\\c{color}}}{_esc(other.text)}")
                    tag = f"{{{pos}{pop}}}" if wi == 0 else f"{{{pos}}}"
                    lines.append(f"Dialogue: 0,{_ts(w_start)},{_ts(w_end)},Sub,,0,0,0,,{tag}{' '.join(parts)}")
            all_cues.append(Cue([Token(cue.text, c_start, c_end)]))

    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return all_cues


def write_srt(path: Path, cues: list[Cue]) -> None:
    def ts(t: float) -> str:
        ms = int(round(max(0.0, t) * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    out = []
    for i, c in enumerate(cues, 1):
        out.append(f"{i}\n{ts(c.start)} --> {ts(c.end)}\n{c.text}\n")
    path.write_text("\n".join(out), encoding="utf-8")
