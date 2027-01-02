"""자막을 뜻 단위로 끊기.

글자 수만 보고 끊으면 "주면 / 돼요.", "리퀴드로 / 시작했어요" 처럼 붙어야 할 말이 갈라진다.
한국어 조사·어미를 보고 '여기서 끊어도 되는 정도'를 매긴 뒤, 전체가 가장 자연스러운 조합을 고른다.
kiwipiepy(형태소 분석기)가 있으면 더 정확하고, 없으면 글자 규칙만으로 한다.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

_WS = re.compile(r"[^\S\u00a0]+")
_lock = threading.Lock()
_kiwi = None

# 앞말에 기대는 말 (앞 단어와 떨어지면 어색하다)
_LEAN = re.compile(r"^(것|거|게|건|걸|수|줄|지|적|때|때문|만큼|대로|뿐|중|채|척|듯|정도|이상|이하|미만|개|명|번|분|원|만|억|"
                   r"가지|종|병|팩|잔|그릇|인분|있|없|보세요|봐요|봤|보니|봤는데|싶|않|못해|못했|주세요|줬|드려|드릴|"
                   r"돼요|되죠|됩니다|했어요|합니다|해요|하죠|이에요|예요|입니다)")
_MODIFIER_WORDS = {"이", "그", "저", "제", "내", "우리", "저희", "한", "두", "세", "네", "첫", "새", "헌", "맨", "각", "전", "총", "약",
                   "단", "딱", "꼭", "더", "덜", "또", "잘", "안", "못", "정말", "진짜", "너무", "아주", "매우", "완전", "가장", "제일",
                   "훨씬", "거의", "바로", "계속", "다시", "이미", "아직", "살짝", "조금", "좀", "많이", "직접", "역시", "무려", "최대", "최소",
                   "이런", "그런", "저런", "어떤", "모든", "여러", "다른", "이렇게", "그렇게", "어떻게", "왜", "처음", "함께", "같이", "그대로"}
_CONNECT = re.compile(r"(고|며|면|서|는데|은데|던데|지만|니까|으니|려고|도록|거나|다가|자마자|듯이|든지|느라|면서|아도|어도|해도|여도|더니)$")
_CONNECT_ADV = {"그리고", "그래서", "그런데", "근데", "하지만", "그러나", "또는", "혹은", "다만", "특히", "그래도", "그러면", "그럼", "따라서", "즉"}


@dataclass
class Tok:
    text: str
    start: float
    end: float


def _load_kiwi():
    global _kiwi
    with _lock:
        if _kiwi is None:
            try:
                from kiwipiepy import Kiwi

                _kiwi = Kiwi()
            except Exception:
                _kiwi = False
    return _kiwi or None


def _bare(s: str) -> str:
    return re.sub(r"[^\w%]", "", s)


def _tags(words: list[str]) -> list[list[tuple[str, str]]] | None:
    """단어(어절)마다 형태소 [(글자, 품사)…]."""
    k = _load_kiwi()
    if k is None:
        return None
    text, spans, pos = "", [], 0
    for w in words:
        w = w.replace("\u00a0", " ")
        if text:
            text += " "
            pos += 1
        spans.append((pos, pos + len(w)))
        text += w
        pos += len(w)
    out: list[list[tuple[str, str]]] = [[] for _ in words]
    try:
        with _lock:
            toks = k.tokenize(text)
    except Exception:
        return None
    j = 0
    for t in toks:
        while j < len(spans) - 1 and t.start >= spans[j][1]:
            j += 1
        out[j].append((t.form, t.tag))
    return out


_AMOUNT = {"최대", "최소", "약", "총", "무려", "평균", "단", "겨우", "딱"}   # 숫자 앞에 붙는 말 → 그 앞에서 끊는 게 자연스럽다


def _name_joints(words: list[str], names) -> set[int]:
    """상품명처럼 갈라지면 안 되는 말이 차지하는 이음매 번호."""
    out = set()
    bare = [_bare(w).lower() for w in words]
    for name in names or ():
        parts = [_bare(x).lower() for x in str(name).split() if _bare(x)]
        if len(parts) < 2:
            continue
        for i in range(len(words)):
            k = 0
            while k < len(parts) and i + k < len(words) and bare[i + k].startswith(parts[k]):
                k += 1
                if bare[i + k - 1] != parts[k - 1]:      # 마지막 단어에는 조사가 붙을 수 있다
                    break
            if k >= 2:
                out.update(range(i, i + k - 1))
    return out


def break_strength(words: list[str], names=()) -> list[float]:
    """단어 i 와 i+1 사이에서 끊어도 되는 정도 0(절대 안 됨)~1(반드시). 길이 = 단어 수 - 1.

    names 안의 이름(상품명)은 중간에서 끊지 않는다 (-1)."""
    tags = _tags(words)
    glued = _name_joints(words, names)
    out = []
    for i in range(len(words) - 1):
        a, b = words[i], words[i + 1]
        if re.search(r"[.!?…]['\"”’)]*$", a):
            out.append(1.0)
            continue
        if re.search(r"[,;:~·]['\"”’)]*$", a):
            out.append(0.92)
            continue
        if i in glued:
            out.append(-1.0)
            continue
        a0, b0 = _bare(a), _bare(b)
        if re.search(r"\d(년|월|일|시|분)$", a0):          # "10월 12일", "3일 동안" 은 붙이고, "12일 / 서울에서" 는 끊어도 된다
            out.append(-0.5 if re.match(r"\d", b0) else 0.03 if re.match(r"동안|정도|전|후|뒤|만에|째|간|이상|이하|이내|내내|넘게|안에|안|반", b0) else 0.42)
        elif b0 in _AMOUNT and a0 not in _MODIFIER_WORDS:
            out.append(0.5)
        elif a0 in _MODIFIER_WORDS:
            out.append(0.10)
        elif re.fullmatch(r"[\d,.]+[%]?", b0) and not re.search(r"(은|는|이|가|을|를|에|로|고|면|서)$", a0):   # 시리즈 3, 버전 2
            out.append(0.03)
        else:
            out.append(_by_tags(a, b, tags[i], tags[i + 1]) if tags and tags[i] and tags[i + 1] else _by_shape(a, b))
    return out


def _by_tags(a: str, b: str, ta: list[tuple[str, str]], tb: list[tuple[str, str]]) -> float:
    ta = [t for t in ta if not t[1].startswith("S") or t[1] in ("SL", "SN", "SH")] or ta
    tb = [t for t in tb if not t[1].startswith("S") or t[1] in ("SL", "SN", "SH")] or tb
    last, first = ta[-1], tb[0]
    # 뒷말이 앞말에 기댄다: 의존 명사(수·것·때문), 보조 용언(먹어 '보다'), '이다'
    if first[1] == "NNB" or first[1].startswith("VX") or first[1] in ("VCP", "XSV", "XSA", "XSN"):
        return 0.02
    if first[0] in ("있", "없") and last[1] in ("NNB", "JKS", "JX", "ETN"):
        return 0.01 if last[1] == "NNB" else 0.06
    if last[1].startswith("N") and first[0] in ("없이", "있", "없", "같", "같이", "나", "들", "되"):   # 거부감 없이, 인기 있는, 꿈 같은
        return 0.03
    if last[1] == "MAJ" or a in _CONNECT_ADV:
        return 0.42
    if last[1] in ("MM", "ETM", "JKG"):                  # 꾸미는 말 + 꾸밈 받는 말
        return 0.05
    if last[1] in ("MAG",):
        return 0.36 if last[0].endswith("없이") else 0.10      # "거부감 없이 / 잘 받아먹어요"
    if last[1] in ("SN", "NR"):
        return 0.20 if last[1] == "SN" and first[1].startswith("NN") and first[1] != "NNB" else 0.04
    if last[1] == "EC":
        verb_next = first[1] in ("VV", "VA", "VX")
        if last[0].endswith("도") and first[0] in ("되", "돼", "괜찮", "좋"):      # "들어가도 되는지", "먹어도 괜찮아요"
            return 0.04
        if last[0] in ("어", "아", "게", "지", "여", "다") and verb_next:
            return 0.05
        if len(_bare(b)) <= 3 and verb_next and last[0] in ("면", "으면", "고", "어서", "아서"):  # "주면 돼요", "보고 싶어요"
            return 0.10
        return 0.80
    if last[1] == "EF":
        return 0.85
    if last[1] == "JC" or a.endswith(("이랑", "랑", "하고", "과", "와")) and last[1].startswith("J"):
        return 0.10
    if last[1] == "JX":
        return 0.62 if last[0] in ("은", "는", "ᆫ") else 0.34
    if last[1] == "JKS":                                   # "마음이 놓이더라고요", "도움이 됐다면": 짧은 주어와 풀이말은 한 덩어리
        return 0.20 if first[1] in ("VV", "VA", "XR") and len(_bare(a)) <= 4 else 0.42
    if last[1] == "ETN":                                   # "주기 / 마음이", "먹기 / 딱"
        return 0.12 if first[1] in ("VV", "VA", "MAG") else 0.45
    if last[1] in ("JKO",):
        return 0.20
    if last[1].startswith("JK"):
        return 0.30
    if last[1].startswith("N") and _bare(b) in _MODIFIER_WORDS and first[1] in ("MAG", "NNG"):   # "우리 아기 / 처음 먹는", "이 버터 / 정말 좋아요"
        return 0.36
    if last[1].startswith("N") or last[1] in ("SL", "SH", "XSN", "XR"):
        return 0.08 if first[1].startswith(("N", "SL", "SN", "X")) else 0.18
    return 0.25


def _by_shape(a: str, b: str) -> float:
    a0, b0 = _bare(a), _bare(b)
    if _LEAN.match(b0) and len(b0) <= 4:
        return 0.04
    if a0 in _MODIFIER_WORDS or re.fullmatch(r"[\d,.]+", a0 or "x"):
        return 0.05
    if a0 in _CONNECT_ADV:
        return 0.42
    if re.search(r"(하는|되는|있는|없는|같은|좋은|많은|던|스러운|로운|적인|한|된|할|될|올|갈|볼|먹는|쓰는|나는|이는)$", a0) and len(a0) >= 2:
        return 0.07
    if len(a0) >= 2 and _CONNECT.search(a0):
        return 0.12 if len(b0) <= 3 and re.match(r"(돼|되|된|싶|있|없|안|못|봐|보|봤|해|했|하|주|줘)", b0) else 0.75
    if len(a0) >= 2 and re.search(r"(은|는)$", a0):
        return 0.58
    if len(a0) >= 2 and re.search(r"(이|가)$", a0):
        return 0.36
    if len(a0) >= 2 and re.search(r"(을|를)$", a0):
        return 0.20
    if re.search(r"(와|과|랑|하고|의)$", a0):
        return 0.10
    if re.search(r"(에서|에게|으로|부터|까지|에|로|도|만)$", a0):
        return 0.30
    return 0.12


def group(tokens: list[Tok], max_chars: int = 12, max_words: int = 4, min_dur: float = 0.55, names=()) -> list[list[Tok]]:
    """단어들을 한 화면에 보여 줄 덩어리로. 모든 나누기 가운데 어색함의 합이 가장 작은 것을 고른다."""
    n = len(tokens)
    if n == 0:
        return []
    br = break_strength([t.text for t in tokens], names) + [1.0]
    size = [len(t.text.replace("\u00a0", "").rstrip(".,…")) for t in tokens]
    INF = 1e18
    cost, prev = [INF] * (n + 1), [0] * (n + 1)
    cost[0] = 0.0
    for j in range(1, n + 1):
        chars = 0
        for i in range(j - 1, -1, -1):
            chars += size[i]
            if j - i > max_words or (chars > max_chars and j - i > 1):
                break
            if any(br[k] >= 0.999 for k in range(i, j - 1)):   # 문장이 끝난 뒤의 말과 섞지 않는다
                break
            c = 0.35                                            # 덩어리 하나마다 조금 (너무 잘게 나누지 않게)
            c += (1 - br[j - 1]) ** 1.5 * 3.0                   # 끊는 자리가 어색할수록 크게
            c += sum(max(0.0, br[k] - 0.55) * 1.6 for k in range(i, j - 1))   # 끊어야 할 자리를 넘어감
            whole = (i == 0 or br[i - 1] >= 0.999) and br[j - 1] >= 0.999
            if chars <= 3 and not whole:                        # "돼요." 한 토막만 남는 것
                c += 1.1 if chars <= 2 else 0.7
            dur = tokens[min(j, n - 1)].start - tokens[i].start if j < n else tokens[j - 1].end - tokens[i].start
            if dur < min_dur:
                c += (min_dur - dur) * 3.0
            c += max(0, chars - 10) * 0.12
            if cost[i] + c < cost[j]:
                cost[j], prev[j] = cost[i] + c, i
    out, j = [], n
    while j > 0:
        i = prev[j]
        out.append(tokens[i:j])
        j = i
    return out[::-1]


def two_lines(words: list[str], width, limit: float, names=()) -> list[int]:
    """한 줄에 안 들어가면 가장 자연스러운 자리에서 두 줄로. 돌려주는 값 = 줄이 시작되는 단어 번호."""
    if len(words) < 2 or width(" ".join(words)) <= limit:
        return [0]
    br = break_strength(words, names)
    best = None
    for k in range(1, len(words)):
        a, b = width(" ".join(words[:k])), width(" ".join(words[k:]))
        over = max(0.0, max(a, b) - limit) / limit
        c = over * 20 + abs(a - b) / limit * 1.0 + (1 - br[k - 1]) * 0.8
        if best is None or c < best[0]:
            best = (c, k)
    return [0, best[1]]


def phrase_points(tokens: list[Tok]) -> list[tuple[float, float]]:
    """컷을 넣기 좋은 순간들 [(시각, 좋은 정도 0~1)]. 다음 말이 시작되기 직전."""
    br = break_strength([t.text for t in tokens])
    out = []
    for i, s in enumerate(br):
        gap = tokens[i + 1].start - tokens[i].end
        out.append((tokens[i + 1].start, min(1.0, s * 0.85 + min(0.25, max(0.0, gap)) * 0.8)))
    return out
