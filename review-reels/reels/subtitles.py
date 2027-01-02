"""자막: 음성 단어 타이밍 → 뜻 단위 덩어리 → ASS(스타일 자막) + SRT + VTT.

화면 배치 (릴스·쇼츠 버튼에 가리지 않는 자리)
- 9:16 (1080x1920): 상단 제목 위에서 190px, 자막 y≈1335 (한 화면 최대 4단어·12자)
- 16:9 (1920x1080): 상단 제목 위에서 48px, 자막 y≈945 (한 화면 최대 5단어·18자)
- 자막 높이는 영상 전체에서 한 자리로 통일하되, 얼굴·제품을 많이 가리면 덜 가리는 자리로 옮긴다
- 노란 강조 박스는 그 말이 나오는 순간에만, 그 장면에서 가장 덜 중요한 자리에 잠깐 뜬다
- 사진에 붙이는 작은 글(날짜·장소)은 앨범처럼 사진 바로 아래에 둔다. 사진이 화면을 꽉 채우면 아래쪽 안전한 자리에 어두운 바탕을 깔고
- 지금 읽는 단어는 노란색. 첫 프레임(0초)부터 제목이 보여 그대로 표지가 된다
"""

from __future__ import annotations

import difflib
import functools
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .phrase import Tok, group, two_lines
from .timeline import Caption, Timeline

YELLOW = "&H0000E6FF&"
WHITE = "&H00FFFFFF&"
SKY = "&H00FFE6B4&"             # 현장에서 들리는 말: 연한 하늘색 (내레이션과 한눈에 구분되게)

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


def token_times(text: str, words: list[tuple[float, float, str]], duration: float) -> list[Tok]:
    """자막 단어마다 시작·끝 시각. words = 음성에서 얻은 (시작, 끝, 글자). 못 찾은 글자는 앞뒤 사이를 나눠 채운다."""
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
        return [Tok(t, i * step, (i + 1) * step) for i, t in enumerate(tokens)]

    joined = "".join(_norm(t) for t in tokens)
    hits: list[tuple[int, int, float, float]] = []          # (글자 시작, 끝, 시각 시작, 끝)
    cursor = 0
    for s, e, wtext in words or []:
        nw = _norm(wtext)
        if not nw:
            continue
        at = joined.find(nw, cursor)
        if at < 0 or at - cursor > 12:
            continue
        s = max(s, hits[-1][3]) if hits else s
        hits.append((at, at + len(nw), s, max(e, s + 0.02)))
        cursor = at + len(nw)
    if not hits:
        lead, tail = 0.05, 0.12
        edge = np.linspace(lead, max(lead + 0.1, duration - tail), total + 1)
        return [Tok(tok, float(edge[a]), float(edge[b])) for tok, (a, b) in zip(tokens, spans)]
    pace = sum(h[3] - h[2] for h in hits) / max(1, sum(h[1] - h[0] for h in hits))   # 글자당 초

    def when(p: int, is_end: bool) -> float:
        for c0, c1, s, e in hits:
            if (c0 < p <= c1) if is_end else (c0 <= p < c1):
                return s + (e - s) * (p - c0) / (c1 - c0)
        before = [h for h in hits if h[1] <= p]
        after = [h for h in hits if h[0] >= p]
        if before and after:
            (_, c1, _, e), (c0, _, s, _) = before[-1], after[0]
            return e + (s - e) * (p - c1) / max(1, c0 - c1) if c0 > c1 else (e if is_end else s)
        if after:
            return max(0.0, after[0][2] - pace * (after[0][0] - p))
        return min(max(duration, before[-1][3]), before[-1][3] + pace * (p - before[-1][1]))

    out = []
    for tok, (a, b) in zip(tokens, spans):
        s = when(a, False) if b > a else (out[-1].end if out else when(a, False))
        e = when(b, True) if b > a else s
        s = max(s, out[-1].start) if out else s
        out.append(Tok(tok, float(s), float(max(e, s + 0.02))))
    return out


@dataclass(frozen=True)
class Layout:
    w: int
    h: int
    sub_size: int
    sub_y: int
    title_size: int
    title_margin: int
    emph_size: int
    emph_y: int
    margin_lr: int
    max_chars: int
    max_words: int
    mark_size: int
    mark_pos: tuple[int, int]
    note_size: int
    note_y: int                    # 사진이 화면을 꽉 채웠을 때 작은 글의 자리


LAYOUTS = {
    "9:16": Layout(1080, 1920, 88, 1335, 68, 190, 80, 1195, 90, 12, 4, 34, (1035, 395), 58, 1530),
    "16:9": Layout(1920, 1080, 70, 945, 56, 48, 64, 835, 160, 18, 5, 30, (1880, 36), 46, 960),
}


def spring_pop(start: float = 0.7, ms: int = 340, zeta: float = 0.45, steps: int = 6) -> str:
    """감쇠 스프링 곡선(살짝 넘쳤다가 제자리)을 ASS \\t 구간 여러 개로 근사한 등장 효과."""
    import math

    w = 2 * math.pi / (ms / 1000 * 0.9)  # 고유 진동수: ms 안에 거의 멈추도록
    wd = w * math.sqrt(1 - zeta ** 2)

    def x(t: float) -> float:
        return 1 - math.exp(-zeta * w * t) * (math.cos(wd * t) + zeta * w / wd * math.sin(wd * t))

    pct = lambda v: int(round(100 * (start + (1 - start) * v)))  # noqa: E731
    tags = [f"\\fscx{pct(0)}\\fscy{pct(0)}"]
    prev = 0
    for k in range(1, steps + 1):
        t_ms = int(round(ms * k / steps))
        v = 100 if k == steps else pct(x(t_ms / 1000))
        tags.append(f"\\t({prev},{t_ms},\\fscx{v}\\fscy{v})")
        prev = t_ms
    return "".join(tags)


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

# ---------------------------------------------------------------- 글자 폭

@functools.lru_cache(maxsize=4)
def _measure(font_file: str):
    """libass 와 같은 기준으로 글자 폭을 재는 함수 (글자 크기 = 위아래 높이의 합)."""
    try:
        from PIL import ImageFont

        f = ImageFont.truetype(font_file, 1000)
        a, d = f.getmetrics()
        return lambda text, size: f.getlength(text) / 1000 * size * 1000 / (a + d)
    except Exception:
        return lambda text, size: sum(0.72 if ord(c) > 0x2E80 else 0.42 for c in text) * size


# ---------------------------------------------------------------- 덩어리와 시각

LEAD = 0.06          # 자막은 말보다 살짝 먼저 떠야 딱 맞게 느껴진다


def screen_text(words: list[str]) -> list[str]:
    """화면에서는 끝의 마침표·쉼표를 뺀다 (물음표·느낌표는 남김)."""
    out = [w.replace("\u00a0", " ") for w in words]
    if out:
        out[-1] = re.sub(r"[.,]+$", "", out[-1]) or out[-1]
    return out


def build_captions(tokens: list[Tok], layout: str, font_file: str, cuts: list[float] = (), total: float = 0.0,
                   names=(), breaks: list[int] = (), own=False) -> list[Caption]:
    """단어 → 화면 자막. breaks = 반드시 새 자막으로 시작할 단어 번호 (장면이 바뀌는 곳).
    own = 사람이 컷에 적은 현장 말: 한 화면에 들어가면 적은 그대로 한 자막이고, 다음 컷으로 넘어가지 않는다.
    True 면 전부, 번호들이면 그 단어에서 시작하는 말만 (나머지는 내레이션이라 컷을 넘어 이어진다)."""
    L = LAYOUTS[layout]
    width = _measure(font_file)
    limit = L.w - 2 * L.margin_lr
    parts, mine, at = [], [], 0
    marks = own if own not in (True, False, None) else ()
    for b in [*sorted(set(breaks) - {0}), len(tokens)]:
        if b > at:
            line, tied = tokens[at:b], own is True or at in marks
            fits = tied and len(line) <= L.max_words and sum(len(t.text.rstrip(".,…")) for t in line) <= L.max_chars
            new = [line] if fits else group(line, L.max_chars, L.max_words, names=names)
            parts += new
            mine += [tied] * len(new)
            at = b
    caps: list[Caption] = []
    for g in parts:
        words = screen_text([t.text for t in g])
        starts = two_lines(words, lambda x: width(x, L.sub_size), limit, names)
        ends = [*starts[1:], len(g)]
        lines = [[(words[k], g[k].start, g[k].end) for k in range(i, j)] for i, j in zip(starts, ends)]
        caps.append(Caption(g[0].start, g[-1].end, lines))
    if not all(mine):
        for c, tied in zip(caps, mine):
            c.live = tied
    # 시각 다듬기: 살짝 먼저 뜨고, 짧은 틈은 이어서 깜빡이지 않게, 화면이 바뀌는 순간과 맞춘다
    for i, c in enumerate(caps):
        last_word = c.end
        c.start = max(0.0, c.start - LEAD)
        nxt = caps[i + 1].start - LEAD if i + 1 < len(caps) else None
        c.end = last_word + 0.30
        if nxt is not None and nxt - last_word < 0.45:
            c.end = nxt
    for i, c in enumerate(caps):
        near = [x for x in cuts if abs(x - c.start) <= 0.13]
        if near:
            x = min(near, key=lambda v: abs(v - c.start))
            if x <= c.words[0][1] + 0.02:
                if i and caps[i - 1].end > x - 0.13:
                    caps[i - 1].end = x
                c.start = x
    for i, c in enumerate(caps):
        if i + 1 < len(caps):
            c.end = min(max(c.end, c.start + 0.3), caps[i + 1].start)
        elif total:
            c.end = min(c.end, total)
        if mine[i]:
            c.end = min([c.end, *(x for x in cuts if x > c.start + 0.1)])
    return caps


# ---------------------------------------------------------------- 강조 문구가 뜰 순간

def badge_time(emphasis: str, tokens: list[Tok], start: float, end: float) -> tuple[float, float]:
    """강조 문구와 같은 말이 나오는 순간에 떠서 잠깐 머문다. 같은 말이 없으면 장면 앞쪽."""
    want = _norm(emphasis)
    joined, owner = "", []
    for i, t in enumerate(tokens):
        n = _norm(t.text)
        joined += n
        owner += [i] * len(n)
    at, till = start + min(0.45, 0.22 * (end - start)), None
    if want and joined:
        m = difflib.SequenceMatcher(None, joined, want, autojunk=False).find_longest_match(0, len(joined), 0, len(want))
        if m.size >= 2:
            at = tokens[owner[m.a]].start - 0.04
            till = tokens[owner[min(len(owner) - 1, m.a + m.size - 1)]].end
    at = max(start + 0.08, min(at, end - min(1.35, 0.6 * (end - start))))
    stay = min(2.3, max(1.2, 0.8 + 0.10 * len(want)))
    out = max(at + stay, (till or 0) + 0.45)
    if end - out < 0.55:                                  # 장면이 곧 끝나면 끝까지 (떴다 바로 사라지지 않게)
        out = end - 0.03
    return round(at, 3), round(min(out, end - 0.02), 3)


# ---------------------------------------------------------------- 자리 고르기

SUB_SPOTS = {"9:16": [(1335, 0.0), (1400, 0.03), (1270, 0.03), (1450, 0.05), (1200, 0.07)],
             "16:9": [(945, 0.0), (985, 0.03), (890, 0.03)]}
SUB_TOP = {"9:16": 560, "16:9": 250}          # 아래쪽이 모두 얼굴일 때만 쓰는 위쪽 자리


def _box(imp: np.ndarray, L, y0: float, y1: float, width: float) -> tuple[float, float]:
    """화면 상자 안의 (중요한 것의 양, 얼굴이 차지한 비율)."""
    g = imp.shape[0]
    a, b = max(0, int(y0 / L.h * g)), min(g, int(np.ceil(y1 / L.h * g)))
    x0, x1 = int((0.5 - width / 2) * g), int(np.ceil((0.5 + width / 2) * g))
    box = imp[a:b, max(0, x0):x1]
    if box.size == 0:
        return 0.0, 0.0
    return float((np.minimum(box, 1.0) ** 1.5).mean()), float((box > 1.4).mean())


def place(tl: Timeline, look_at, layout: str, lines_in_title: int = 1) -> None:
    """자막 한 자리(영상 전체 공통)와 강조 박스 자리(그때그때)를 정한다. look_at(t) → 화면 중요도 지도.

    시리즈마다 같은 틀을 유지하도록 자막은 기본 자리(9:16 이면 1335)를 지킨다.
    얼굴을 자주 가릴 때만 옮기고, 물건 위에 겹치는 정도로는 조금만 움직인다."""
    L = LAYOUTS[layout]
    maps = [(c, look_at((c.start + c.end) / 2)) for c in tl.captions[:: max(1, len(tl.captions) // 40)]]
    half = L.sub_size * 0.62
    total = sum(max(0.1, c.end - c.start) for c, _ in maps) or 1.0

    def cost(y: float) -> tuple[float, float]:
        got = [(_box(m, L, y - half, y + half, 0.68), max(0.1, c.end - c.start)) for c, m in maps]
        return sum(v[0] * w for v, w in got) / total, sum((v[1] > 0.12) * w for v, w in got) / total

    y_sub, (thing, face) = L.sub_y, cost(L.sub_y)
    if face > 0.25:
        spots = [*SUB_SPOTS[layout], (SUB_TOP[layout], 0.10)]
        y_sub = min(spots, key=lambda s: cost(s[0])[1] * 1.0 + cost(s[0])[0] * 0.2 + s[1])[0]
    else:
        for y, tax in SUB_SPOTS[layout][1:]:
            v, f = cost(y)
            if f <= face and v + tax < thing * 0.6:       # 확실히(40% 넘게) 덜 가릴 때만
                thing, y_sub = v + tax, y
    tl.caption_y[layout] = int(y_sub)
    title_bottom = L.title_margin + lines_in_title * L.title_size * 1.05 + 44 if tl.title else L.title_margin - 60
    hb = L.emph_size + 48                                 # 강조 박스 높이 (아래쪽 끝이 기준점)
    spots = [(y_sub - half - 26, 0.0), (title_bottom + hb + 20, 0.05), (y_sub - half - 26 - hb * 1.3, 0.04)]
    if layout == "9:16":
        spots += [(y_sub + half + hb + 22, 0.10)]
    ok = [(y, tax) for y, tax in spots if y - hb > title_bottom + 12 and y < L.h * (0.79 if layout == "9:16" else 0.97)
          and not (y - hb < y_sub + half and y > y_sub - half)] or [spots[0]]
    boxes = [b for b in tl.badges if b.kind == "box"]
    if not boxes:
        return

    def bad(y: float, tax: float) -> float:              # 강조 박스 전체를 그 자리에 놓았을 때 가리는 정도
        got = []
        for b in boxes:
            m = np.mean([look_at(t) for t in np.linspace(b.start + 0.1, b.end - 0.1, 3)], axis=0)
            v, f = _box(m, L, y - hb, y, min(0.85, 0.12 + 0.07 * len(b.text)))
            got.append(v + 2.0 * f)
        return float(np.mean(got)) + tax

    first = bad(*ok[0])
    best = min(ok, key=lambda s: bad(*s))
    y = best[0] if bad(*best) < first * 0.65 else ok[0][0]   # 많이 나을 때만 옮긴다. 한 영상 안에서는 늘 같은 자리
    for b in boxes:
        b.y[layout] = int(y)


def big_size(text: str, L: Layout) -> float:
    """가운데 큰 글의 글자 크기. 짧으면(3·2·1, 2027!) 더 크게."""
    return (0.24 if len(text) <= 5 else 0.13) * min(L.w, 0.7 * L.h)


def stamp_size(text: str, L: Layout) -> tuple[float, float]:
    """도장의 (폭, 높이). 두세 글자가 가장 알맞다."""
    size = (0.155 if len(text) <= 3 else 0.115) * min(L.w, 0.7 * L.h)
    return size * (0.92 * len(text) + 0.75), size * 1.5


def _stamp(b, L: Layout, layout: str, width) -> list[str]:
    """빨간 도장: 둥근 네모 테두리 안의 글자. 크게 내려와 쾅 찍힌다."""
    text = _esc(clean_text(b.text))
    w, h = stamp_size(text, L)
    size = min(h / 1.5, (w - 0.5 * h) / max(0.1, width(text, 100) / 100))
    x, y, t, r = b.x.get(layout, int(0.72 * L.w)), b.y.get(layout, int(0.34 * L.h)), 0.075 * h, 0.16 * h

    def ring(d: float, back: bool) -> str:
        """둥근 네모. 안쪽 것은 거꾸로 돌려 구멍이 된다."""
        a, c, q = d, 0.45 * (r - d), r
        pts = [(q, a), (w - q, a), (w - a - c, a), (w - a, a + c), (w - a, q), (w - a, h - q), (w - a, h - a - c), (w - a - c, h - a), (w - q, h - a),
               (q, h - a), (a + c, h - a), (a, h - a - c), (a, h - q), (a, q), (a, a + c), (a + c, a), (q, a)]
        if back:
            pts = pts[::-1]
            kinds = ["m", "b", "", "", "l", "b", "", "", "l", "b", "", "", "l", "b", "", "", "l"]
        else:
            kinds = ["m", "l", "b", "", "", "l", "b", "", "", "l", "b", "", "", "l", "b", "", ""]
        return " ".join(f"{k} {px:.0f} {py:.0f}".strip() for k, (px, py) in zip(kinds, pts))

    hit = ("\\fscx190\\fscy190\\alpha&H70&\\t(0,110,0.6,\\fscx94\\fscy94\\alpha&H00&)\\t(110,190,\\fscx100\\fscy100)")
    look = f"\\an5\\pos({x},{y})\\frz11\\1c&H2A26CC&\\3c&HFFFFFF&\\shad0\\fad(0,140){hit}"
    span = f"{_ts(b.start)},{_ts(b.end)},Sub,,0,0,0,,"
    paper = look.replace("&H2A26CC&", "&HFFFFFF&", 1).replace("&H70&", "&HA0&", 1).replace("&H00&", "&H30&", 1)
    return [f"Dialogue: 4,{span}{{{paper}\\bord0\\p1}}{ring(0, False)}{{\\p0}}",          # 바탕이 빨갛거나 어지러워도 읽히게 흰 종이를 깐다
            f"Dialogue: 5,{span}{{{look}\\bord3\\p1}}{ring(0, False)} {ring(t, True)}{{\\p0}}",
            f"Dialogue: 6,{span}{{{look}\\bord2\\fs{size:.0f}}}{text}"]


NOTE_SPOTS = {"9:16": [(1530, 0.0), (1400, 0.03), (440, 0.03)], "16:9": [(960, 0.0), (870, 0.03), (230, 0.03)]}


def place_notes(tl: Timeline, regions: list[tuple[int, int, int, int]], look_at, layout: str, height: int) -> None:
    """작은 글의 자리. 사진 아래 여백이 있으면 그곳, 없으면 사진 위에서 얼굴·손을 덜 가리는 자리.
    regions = 컷마다 그림이 놓인 자리 (x, y, 폭, 높이), height = 그 화면의 높이."""
    L = LAYOUTS[layout]
    runs: list[list] = []                                    # 가운데 큰 글은 얼굴을 피해서. 3·2·1 처럼 이어지면 모두 같은 자리
    for b in sorted((b for b in tl.badges if b.kind == "big"), key=lambda b: b.start):
        if runs and b.start - runs[-1][-1].end < 0.3:
            runs[-1].append(b)
        else:
            runs.append([b])
    for run in runs:
        maps = [look_at((b.start + b.end) / 2) for b in run]
        said = any(c.start < run[-1].end and c.end > run[0].start for c in tl.captions) * tl.caption_y.get(layout, L.sub_y)

        def bad(y: float) -> float:
            """그 자리가 얼굴을 가리는 정도. 어디에 놓아도 얼굴에 걸리면 눈·코(얼굴 한가운데)에서 먼 쪽이 낫다."""
            got = []
            for b, m in zip(run, maps):
                half, wide = 0.55 * big_size(b.text, L), min(0.9, 0.8 * len(b.text) * big_size(b.text, L) / L.w)
                thing, face = _box(m, L, y * L.h - half, y * L.h + half, wide)
                rows = np.flatnonzero((m > 1.4).any(axis=1))
                near = max(0.0, 1 - abs(y - (float(rows.mean()) + 0.5) / len(m)) / 0.45) if face > 0.05 else 0.0
                got.append(thing + 2 * face + 0.5 * near + 5.0 * bool(said and abs(y * L.h - said) < half + L.sub_size))
            return float(np.mean(got))

        spot = min(((0.70, 0.0), (0.78, 0.01), (0.60, 0.03), (0.36, 0.04), (0.25, 0.05)), key=lambda s: bad(s[0]) + s[1])[0]
        for b in run:
            b.y[layout] = int(spot * L.h)
    for b in tl.badges:
        if b.kind == "stamp":                                # 도장은 얼굴과 자막을 비켜 한쪽 구석에
            imp, (sw, sh) = look_at((b.start + b.end) / 2), stamp_size(b.text, L)
            cap_y = tl.caption_y.get(layout, L.sub_y)
            spots = [(x, y, tax) for y, tax in ((0.34, 0.0), (0.46, 0.02), (0.24, 0.03), (0.83, 0.05)) for x in (0.72, 0.28)]

            def covers(x: float, y: float) -> float:
                g = len(imp)
                box = imp[max(0, int((y - 0.6 * sh / L.h) * g)): int(np.ceil((y + 0.6 * sh / L.h) * g)),
                          max(0, int((x - 0.55 * sw / L.w) * g)): int(np.ceil((x + 0.55 * sw / L.w) * g))]
                clash = abs(y * L.h - cap_y) < 0.6 * sh + L.sub_size
                return (float((np.minimum(box, 1.0) ** 1.5).mean() + 3 * (box > 1.4).mean()) if box.size else 9.0) + 5.0 * clash

            x, y, _ = min(spots, key=lambda s: covers(s[0], s[1]) + s[2])
            b.x[layout], b.y[layout] = int(x * L.w), int(y * L.h)
        if b.kind == "note":
            _, y, _, h = regions[tl.shot_at(b.start + 0.02)]
            under = (y + h) * L.h / height + 0.75 * L.note_size + 26
            b.y[layout], b.plate = int(under), under > L.note_y
            if b.plate:
                imp, half = look_at((b.start + b.end) / 2), 0.62 * L.note_size + 17
                wide = min(0.85, 0.08 + 0.03 * len(b.text))
                hidden = lambda y: (lambda v, f: v + 2 * f)(*_box(imp, L, y - half, y + half, wide))  # noqa: E731
                b.y[layout] = min(NOTE_SPOTS[layout], key=lambda s: hidden(s[0]) + s[1])[0]


# ---------------------------------------------------------------- ASS

def _styles(L, family: str) -> str:
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {L.w}
PlayResY: {L.h}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: None

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{family},{L.sub_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,7,3,5,{L.margin_lr},{L.margin_lr},0,1
Style: Title,{family},{L.title_size},&H00FFFFFF,&H00FFFFFF,&H40000000,&H40000000,-1,0,0,0,100,100,0,0,3,22,0,8,{L.margin_lr},{L.margin_lr},{L.title_margin},1
Style: Emph,{family},{L.emph_size},&H00141414,&H00141414,&H0000E6FF,&H0000E6FF,-1,0,0,0,100,100,0,0,3,22,0,2,{L.margin_lr},{L.margin_lr},0,1
Style: Note,{family},{L.note_size},&H00FFFFFF,&H00FFFFFF,&H70000000,&H90000000,-1,0,0,0,100,100,2,0,1,3,1,5,{L.margin_lr},{L.margin_lr},0,1
Style: NotePlate,{family},{L.note_size},&H00FFFFFF,&H00FFFFFF,&H58000000,&H58000000,-1,0,0,0,100,100,2,0,3,17,0,5,{L.margin_lr},{L.margin_lr},0,1
Style: Mark,{family},{L.mark_size},&H60FFFFFF,&H60FFFFFF,&H90000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,9,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_ass(path: Path, tl: Timeline, layout: str, font_family: str, font_file: str, style: str = "highlight",
              watermark: str = "") -> None:
    L = LAYOUTS[layout]
    width = _measure(font_file)
    limit = L.w - 2 * L.margin_lr
    total = tl.duration
    out: list[str] = []

    def heading(title: str, a: float, b: float, tag: str) -> None:
        text = wrap_title(title)
        widest = max(width(x, L.title_size) for x in text.split("\\N"))
        if widest > L.w - 100:                            # 제목이 너무 길면 글자를 줄여서라도 안에 넣는다
            k = max(55, int(100 * (L.w - 100) / widest))
            tag += f"{{\\fscx{k}\\fscy{k}}}"
        out.append(f"Dialogue: 2,{_ts(a)},{_ts(b)},Title,,0,0,0,,{tag}{text}")

    if clean_text(tl.title):
        # 페이드 없이 0초부터 보이게 → 첫 프레임이 그대로 표지(제목 포함)가 된다
        heading(tl.title, 0.0, total if tl.title_until is None else tl.title_until, "{\\fad(0,200)}" if tl.title_until is not None else "")
    for b in tl.badges:
        if b.kind == "title" and clean_text(b.text):
            heading(b.text, b.start, b.end, "{\\fad(260,220)}")
    if clean_text(watermark):
        mx, my = L.mark_pos
        out.append(f"Dialogue: 3,{_ts(0)},{_ts(total)},Mark,,0,0,0,,{{\\an9\\pos({mx},{my})}}{_esc(clean_text(watermark))}")
    emph_pop = spring_pop(0.72, 320)
    for b in tl.badges:
        text = _esc(clean_text(b.text))
        if b.kind == "title":
            continue
        if b.kind == "stamp":
            out += _stamp(b, L, layout, width)
            continue
        if b.kind == "big":
            size = int(min(big_size(text, L), 0.86 * L.w / max(0.1, width(text, 100) / 100)))
            out.append(f"Dialogue: 4,{_ts(b.start)},{_ts(b.end)},Sub,,0,0,0,,"
                       f"{{\\an5\\pos({L.w // 2},{b.y.get(layout, int(0.70 * L.h))})\\fs{size}\\bord12\\fad(0,120){spring_pop(0.55, 300)}}}{text}")
            continue
        if b.kind == "note":
            w, x, y = width(text, L.note_size) + 2 * len(text), L.w // 2, b.y.get(layout, L.note_y)
            k = f"\\fs{int(L.note_size * limit / w)}" if w > limit else ""
            look = "NotePlate" if b.plate else "Note"
            out.append(f"Dialogue: 1,{_ts(b.start)},{_ts(b.end)},{look},,0,0,0,,"
                       f"{{\\move({x},{y + 14},{x},{y},0,360)\\fad(300,220){'' if b.plate else chr(92) + 'blur2'}{k}}}{text}")
            continue
        w = width(text, L.emph_size) + 44
        k = f"\\fs{int(L.emph_size * (L.w - 80) / w)}" if w > L.w - 80 else ""
        out.append(f"Dialogue: 1,{_ts(b.start)},{_ts(b.end)},Emph,,0,0,0,,"
                   f"{{\\pos({L.w // 2},{b.y.get(layout, L.emph_y)})\\fad(80,140){k}{emph_pop}}}{text}")
    y = tl.caption_y.get(layout, L.sub_y)
    pop = spring_pop(0.90, 180, zeta=0.6, steps=4)
    for i, c in enumerate(tl.captions if style != "off" else []):
        pos = f"\\pos({L.w // 2},{y})"
        widest = max(width(" ".join(_esc(w[0]) for w in ln), L.sub_size) for ln in c.lines)
        if widest > limit:                                # 아주 긴 한 단어
            pos += f"\\fs{int(L.sub_size * limit / widest)}"
        fresh = i == 0 or c.start - tl.captions[i - 1].end > 0.25     # 이어지는 자막은 튀지 않게
        enter = pop if fresh else spring_pop(0.95, 140, zeta=0.7, steps=3)
        words = c.words
        if c.live:                                        # 현장 말은 낱말을 따라가지 않고 통째로 (시각을 사람이 어림으로 적었다)
            body = "\\N".join(" ".join(_esc(w[0]) for w in ln) for ln in c.lines)
            out.append(f"Dialogue: 0,{_ts(c.start)},{_ts(c.end)},Sub,,0,0,0,,{{{pos}{pop}\\c{SKY}}}{body}")
            continue
        if style == "plain":
            body = "\\N".join(" ".join(_esc(w[0]) for w in ln) for ln in c.lines)
            out.append(f"Dialogue: 0,{_ts(c.start)},{_ts(c.end)},Sub,,0,0,0,,{{{pos}{enter}}}{body}")
            continue
        for wi, w in enumerate(words):
            a = c.start if wi == 0 else max(c.start, w[1] - LEAD / 2)
            z = words[wi + 1][1] - LEAD / 2 if wi + 1 < len(words) else c.end
            z = min(max(z, a), c.end)
            if z - a < 0.02:
                continue
            k, rows = 0, []
            for ln in c.lines:
                row = []
                for other in ln:
                    row.append(f"{{\\c{YELLOW if k == wi else WHITE}}}{_esc(other[0])}")
                    k += 1
                rows.append(" ".join(row))
            tag = f"{{{pos}{enter}}}" if wi == 0 else f"{{{pos}}}"
            out.append(f"Dialogue: 0,{_ts(a)},{_ts(z)},Sub,,0,0,0,,{tag}" + "\\N".join(rows))
    path.write_text(_styles(L, font_family) + "\n".join(out) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- SRT · VTT

def _clock(t: float, sep: str) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def write_srt(path: Path, caps: list[Caption]) -> None:
    path.write_text("\n".join(f"{i}\n{_clock(c.start, ',')} --> {_clock(c.end, ',')}\n{c.text}\n"
                              for i, c in enumerate(caps, 1)), encoding="utf-8")


def write_vtt(path: Path, caps: list[Caption]) -> None:
    """웹·유튜브용 WebVTT 자막 (내용은 SRT 와 같음)."""
    out = ["WEBVTT", ""]
    for c in caps:
        out += [f"{_clock(c.start, '.')} --> {_clock(c.end, '.')}", c.text, ""]
    path.write_text("\n".join(out), encoding="utf-8")
