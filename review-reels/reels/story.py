"""말의 내용 보기: 눈길을 끄는 시작 · 온전한 끝 · 핵심 낱말 → 제목, 해시태그, 길이에 맞게 추리기."""

from __future__ import annotations

import math
import re

import numpy as np

from .narration import TURN
from .phrase import _CONNECT, _CONNECT_ADV, _bare, _load_kiwi, _lock

GREETING = re.compile(r"^(안녕하세요|안녕|여러분|반갑습니다|네|자|아|어|음)(?=[,.!~\s]|$)[,.!~\s]*")
STRONG = re.compile(r"(비밀|꿀팁|팁|이유|방법|비결|실수|절대|무조건|사실|충격|꼭|처음|최고|최악|추천|차이|진짜|솔직|정답|주의|후회|반전|딱 하나|한 가지|세 가지)")
_LAUGH = re.compile(r"[\s,.]*(하하+|호호+|히히+|헤헤+|ㅋㅋ+|ㅎㅎ+|아이고|어머|와우|우와)[\s,.!~]*$")
_ASKS = re.compile(r"(왜|어떻게|어떨까|얼마|뭐|무엇|뭘|누구|어디|언제|몇|어떤|어느|과연|진짜|정말|될까|일까)")
_WRAP = re.compile(r"(추천|만족|결론|최고|강추|후회|재구매|또 (사|갈|살|올)|다시 (사|갈|살|올)|감사|다음에|댓글|구독|저장|팔로우|안녕히)")
_POINTING = re.compile(r"^(이거|그거|저거|이게|그게|저게|이건|그건|여기|거기|저기|이렇게|그렇게|얘|걔)")
_LEANING = re.compile(r"(그니까|그러니까|그래|왜냐하면|거기에|거기서|이제|또|및|일단|뭐|막|그때|이때|그날|그중에?|그것도|그걸로|그러다가?|그렇게|결국|덕분에)$")
_DULL = {"영상", "오늘", "지금", "이번", "다음", "정도", "생각", "부분", "느낌", "경우", "얘기", "이야기", "사람", "시간", "때문", "하나", "마지막",
         "여러분", "시작", "안녕", "구독", "좋아요", "진짜", "정말", "처음", "나중", "사실", "그때", "이때", "요즘"}


def nouns_of(texts: list[str]) -> list[set[str]]:
    """문장마다 뜻이 있는 명사들 (것·수·저 같은 말은 뺀다)."""
    k = _load_kiwi()
    out = []
    for t in texts:
        if k is None:
            out.append({w for w in (re.sub(r"(은|는|이|가|을|를|에|에서|으로|로|도|만|의|와|과)$", "", _bare(x)) for x in t.split()) if len(w) >= 2})
            continue
        with _lock:
            toks = k.tokenize(t)
        out.append({x.form for x in toks if x.tag in ("NNG", "NNP", "SL", "SH") and (len(x.form) > 1 or x.tag == "SL")})
    return out


def word_weights(nouns: list[set[str]]) -> dict[str, float]:
    """핵심 낱말: 영상 전체에서 여러 번 나오는 명사일수록 무겁게 (0~1)."""
    tf: dict[str, int] = {}
    for x in nouns:
        for w in x:
            tf[w] = tf.get(w, 0) + 1
    top = max(tf.values(), default=1)
    return {w: math.log(1 + c) / math.log(1 + top) for w, c in tf.items()}


def leaning(text: str) -> bool:
    """앞말을 들어야 알아듣는 시작인지 (그래서·근데·왜냐하면…)."""
    head = text.strip().split(" ")[0].strip(",.") if text.strip() else ""
    return bool(head in _CONNECT_ADV or TURN.match(text.strip()) or _LEANING.match(head))


def opening(text: str, before: float = 0.0, scene: bool = False) -> float:
    """이 문장으로 시작하면 처음 보는 사람도 눈길이 가는지 (대략 0~1). before = 앞의 쉼(초), scene = 화면이 바뀌는 곳."""
    t = text.strip()
    v = 0.45 + 0.20 * min(1.0, before / 1.2) + 0.10 * scene
    if not t:
        return v
    if leaning(t):
        v -= 0.45
    if re.match(r"(이거|그거|이게|그게|이건|그건|거기|걔|얘)", t):
        v -= 0.12
    if GREETING.match(t):
        v -= 0.25
    v += 0.28 * t.endswith("?") + 0.18 * bool(STRONG.search(t)) + 0.08 * bool(re.search(r"\d", t))
    return v + 0.08 * (len(t.replace(" ", "")) <= 26)


def _ends(text: str) -> bool:
    """문장을 끝맺는 어미로 끝나는지 (낱말로 뚝 끝나면 False)."""
    k = _load_kiwi()
    if k is None:
        return bool(re.search(r"(요|다|죠|까|네|군|라|어|지|야|해|돼|봐|래|구나|거든)[.!?…~]*$", text))
    with _lock:
        tags = [x.tag for x in k.tokenize(text) if not x.tag.startswith("S")]
    return bool(tags) and tags[-1] in ("EF", "IC")


def closing(text: str, after: float = 0.0, scene: bool = False) -> float:
    """이 문장으로 끝나면 이야기가 온전히 마무리되는지."""
    t = text.strip()
    v = 0.35 + 0.25 * min(1.0, after / 1.0) + 0.10 * scene
    if not t:
        return v
    v += 0.25 if _ends(t) else -0.35
    if _CONNECT.search(re.sub(r"[.!?…~,]+$", "", t)):
        v -= 0.45
    v += 0.30 * bool(_WRAP.search(t)) - 0.20 * bool(re.match(r"(다만|하지만|근데|그런데|단점|아쉬)", t))
    return v - 0.12 * t.endswith("?")


_TOPIC = re.compile(r"(?P<it>.{2,40}?)(을|를|에 대해서?|에 대한 (이야기|얘기)를?)\s*(소개|리뷰|추천|알려|알아|이야기|얘기|보여|말씀|설명|만들어|비교|정리|준비|가져왔|가지고 왔|언박싱|개봉)")
_LEAD = re.compile(r"^(오늘은|오늘|이번에는?|이번엔|지금부터|제가|저는|저희가|여러분께?|바로|드디어|그럼|간단히|간단하게|한번|한 번)\s+")


def topic(texts: list[str], most: int = 18) -> str:
    """'오늘은 제가 ○○를 소개할게요' 처럼 무엇에 관한 영상인지 밝히는 말에서 ○○ 를 꺼낸다. 없으면 빈 문자열."""
    for t in texts[: max(4, len(texts) // 4)]:
        m = _TOPIC.search(GREETING.sub("", t.strip()))
        if not m:
            continue
        c = m["it"].strip(" ,.")
        for _ in range(5):
            c = _LEAD.sub("", c)
        words = c.split()
        while len(_bare("".join(words))) > most:
            words = words[1:]
        c = " ".join(words)
        if len(_bare(c)) >= 2 and nouns_of([c])[0] and not _POINTING.match(words[-1]):
            return c
    return ""


def headline(texts: list[str], most: int = 18, weights: dict[str, float] | None = None) -> str:
    """말한 문장들에서 화면 제목으로 쓸 만한 말. 마땅한 게 없으면 빈 문자열 (어색한 제목보다 없는 편이 낫다)."""
    about = topic(texts, most)
    if about:
        return about
    best = (0.55, "")
    n = max(1, len(texts))
    for i, t in enumerate(texts):
        for part in re.split(r"(?<=[.!?…])\s+|,\s+", t.strip()):
            c = part.strip(" ,.~…\"'“”")
            for _ in range(3):
                c = GREETING.sub("", c).strip(" ,.")
                head = c.split(" ")[0] if c else ""
                if head == "바로" or head in _CONNECT_ADV or (_LEANING.match(head) and head not in ("결국", "덕분에")):
                    c = c[len(head):].strip(" ,.")
            c = _LAUGH.sub("", c).strip(" ,.~")
            size = len(_bare(c))
            if not 5 <= size <= most or _POINTING.match(c):
                continue
            ns = nouns_of([c])[0]
            if not ns:
                continue
            ask = part.rstrip("\"'”").endswith("?")
            v = 0.25 + 0.12 * min(3, len(ns)) + min(0.35, sum((weights or {}).get(x, 0.0) for x in ns) * 0.25)
            v += 0.12 * (not _ends(c)) - 0.18 * bool(re.search(r"(더라고요?|거든요?|거야|거예요|다니까요?|[았었했]어요?|있지)$", c))   # 제목은 말투보다 이름에 가깝다
            v += (0.30 if ask and _ASKS.search(c) else 0.05 * ask) + 0.18 * bool(STRONG.search(c)) + 0.10 * bool(re.search(r"\d", c))
            v += 0.40 * (1 - i / n) ** 2 - 0.60 * bool(_CONNECT.search(c)) - 0.10 * (size > 14)   # 무슨 이야기인지는 대개 앞에서 밝힌다
            if v > best[0]:
                best = (v, c + ("?" if ask and not c.endswith("?") else ""))
    return best[1]


def hashtags(texts: list[str], most: int = 6) -> list[str]:
    """말에서 되풀이되는 핵심 낱말로 해시태그. 두 번 이상 나온 것만."""
    tf: dict[str, int] = {}
    for x in nouns_of(texts):
        for w in x:
            if w not in _DULL and len(w) >= 2:
                tf[w] = tf.get(w, 0) + 1
    top = sorted((w for w, c in tf.items() if c >= 2), key=lambda w: (-tf[w], -len(w)))
    return [f"#{w}" for w in top[:most]]


def condense(texts: list[str], seconds: list[float], gaps: list[float], target: float) -> list[int]:
    """목표 길이에 맞게 덜 중요한 문장을 뺀다. 남길 문장 번호들을 돌려준다.

    내용이 많은 문장을 남기되, 이어지는 문장끼리 남기고(뚝뚝 끊기지 않게), '그래서' 처럼 앞말에 기대는 문장이
    혼자 남지 않게 한다. 시작 문장은 눈길을 끌고 마지막 문장은 끝맺는 말이 되도록 전체를 한꺼번에 고른다."""
    n = len(texts)
    if n == 0 or sum(seconds) <= target:
        return list(range(n))
    ns = nouns_of(texts)
    w = word_weights(ns)
    value = [s * (0.35 + min(1.3, sum(w[x] for x in ns[i]) / max(0.6, s) / 0.45)) for i, s in enumerate(seconds)]
    first = [2.0 * opening(t, gaps[i - 1] if i else 2.0) for i, t in enumerate(texts)]
    for i, t in enumerate(texts):                                     # 무엇에 관한 영상인지 밝히는 문장은 꼭 남긴다
        if topic([t]):
            value[i] += 3.0
    last = [2.5 * closing(t, gaps[i] if i < n - 1 else 2.0) for i, t in enumerate(texts)]
    jump = [1.0 + 1.2 * leaning(t) for t in texts]                    # 바로 앞 문장을 빼고 이 문장으로 올 때
    drop = [0.8 * (last[i] < 0.9) for i in range(n)]                  # 말을 맺지 않은 채 건너뛸 때
    T = int(target * 10)
    size = [max(1, int(np.ceil(s * 10))) for s in seconds]
    LOW = -1e9
    keep, skip = np.full(T + 1, LOW), np.full(T + 1, LOW)             # 바로 앞 문장을 남겼을 때 / 뺐을 때의 최고 점수
    path_k, path_s = np.zeros((n, T + 1), np.int8), np.zeros((n, T + 1), np.int8)
    best = (LOW, 0, 0)
    for i in range(n):
        k2 = np.full(T + 1, LOW)
        d = size[i]
        if d <= T:
            a, b = keep[: T + 1 - d], skip[: T + 1 - d] - jump[i]     # 이어서 / 건너뛴 뒤에
            k2[d:] = np.maximum(a, b) + value[i]
            path_k[i, d:] = np.where(a >= b, 1, 2)
            if first[i] + value[i] > k2[d]:                           # 여기서 시작
                k2[d], path_k[i, d] = first[i] + value[i], 0
        s1 = keep - (drop[i - 1] if i else 0.0)
        s2 = np.maximum(s1, skip)
        path_s[i] = np.where(s1 >= skip, 1, 2)
        keep, skip = k2, s2
        t = int(np.argmax(keep))
        if keep[t] + last[i] > best[0]:
            best = (float(keep[t] + last[i]), i, t)
    _, i, t = best
    out, state = [], 1                                                # 거꾸로 따라가며 남긴 문장을 모은다
    while i >= 0:
        if state == 1:
            out.append(i)
            state = int(path_k[i, t])
            t -= size[i]
            if state == 0:
                break
        else:
            state = int(path_s[i, t])
        i -= 1
    return out[::-1]
