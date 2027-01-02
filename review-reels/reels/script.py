"""리뷰 대본 만들기.

- claude  : 사진/영상 대표 프레임 + 리뷰 정보를 Claude 에게 보여주고 장면별 대본(JSON) 생성
- template: API 키 없이 입력한 정보로 대본 자동 구성
- 직접 입력: 한 줄 = 한 장면  (예: "[2] 겉은 바삭, 속은 촉촉해요 | 겉바속촉")
"""

from __future__ import annotations

import base64
import importlib.util
import json
import re
from dataclasses import asdict, dataclass, field

from .config import CATEGORIES, DEFAULT_MODEL, TONES, ReviewInfo
from .media import Media


@dataclass
class Scene:
    narration: str
    emphasis: str = ""                       # 화면 강조 문구 (선택)
    media: list[int] = field(default_factory=list)  # 0부터 시작하는 미디어 번호
    speak: str = ""                          # 음성으로 읽을 문장 (비우면 narration). 자막은 항상 narration
    # (선택) 컷 지정: near = 이 시각이 보이는 좋은 구간을 알아서, at = 정확히 이 시각부터
    # {"media":0,"near":4.2} · {"media":0,"at":4.2,"zoom":1.3,"focus":[0.5,0.4],"move":"in"}
    hints: list[dict] = field(default_factory=list)


def tidy_tags(tags) -> list[str]:
    """해시태그 모양 맞추기: 빠진 # 을 붙이고, 띄어쓴 것은 붙이고, 겹친 것은 한 번만."""
    out = ["#" + "".join(str(t).replace("#", " ").split()) for t in tags or []]
    return list(dict.fromkeys(t for t in out if t != "#"))


@dataclass
class Script:
    title: str
    scenes: list[Scene]
    hashtags: list[str] = field(default_factory=list)
    post_caption: str = ""
    source: str = "template"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict, n_media: int) -> "Script":
        scenes = []
        for s in d.get("scenes", []):
            narr = str(s.get("narration") or "").strip()
            if not narr:
                continue
            media = [int(x) for x in s.get("media", []) if str(x).lstrip("-").isdigit()]
            media = [m for m in media if 0 <= m < n_media]
            hints = [h for h in (s.get("hints") or s.get("shots") or []) if isinstance(h, dict)]
            scenes.append(Scene(narr, str(s.get("emphasis") or "").strip(), media,
                                str(s.get("speak") or "").strip(), hints))
        sc = cls(
            title=str(d.get("title") or "").strip(),
            scenes=scenes,
            hashtags=tidy_tags(d.get("hashtags")),
            post_caption=str(d.get("post_caption") or "").strip(),
            source=str(d.get("source") or "edited"),
        )
        sc.fill_missing_media(n_media)
        return sc

    def fill_missing_media(self, n_media: int, grades: list[float] | None = None) -> None:
        """미디어가 지정되지 않은 장면에 순서대로 배정하고, 안 쓰인 미디어도 끼워 넣는다.

        grades 를 주면(0~1) 많이 흔들리거나 흐린 소재는 끼워 넣지 않는다."""
        if n_media == 0 or not self.scenes or (grades is None and all(s.media for s in self.scenes)):
            return
        used = {m for s in self.scenes for m in s.media}
        unused = [i for i in range(n_media) if i not in used and (grades is None or grades[i] >= 0.35)]
        nxt = 0
        for s in self.scenes:
            if not s.media:
                if unused:
                    s.media = [unused.pop(0)]
                else:
                    s.media = [nxt % n_media]
                    nxt += 1
        # 남은 미디어는 미디어가 1개뿐인 장면에 추가 컷으로 붙임
        i = 0
        while unused and i < len(self.scenes) * 2:
            s = self.scenes[i % len(self.scenes)]
            if len(s.media) < 3:
                s.media.append(unused.pop(0))
            i += 1

    def caption_text(self) -> str:
        tags = " ".join(self.hashtags)
        return f"{self.post_caption}\n\n{tags}".strip()

    def youtube_caption(self, max_tags: int = 2) -> str:
        """유튜브(16:9)용 설명: 제목 + 본문 + 해시태그 2개 (광고·협찬 표기는 항상 남김)."""
        must = [h for h in self.hashtags if h in ("#광고", "#협찬")]
        tags = (must + [h for h in self.hashtags if h not in must])[:max(max_tags, len(must))]
        title = self.title.replace("\n", " ").replace(" / ", " ").strip()
        return "\n\n".join(x for x in (title, self.post_caption, " ".join(tags)) if x).strip()


# ---------------------------------------------------------------- 직접 입력

_LINE = re.compile(r"^\s*(?:\[(?P<m>[\d,\s]+)\])?\s*(?P<n>[^|]+?)\s*(?:\|\s*(?P<e>.+))?\s*$")


def parse_manual(text: str, info: ReviewInfo, n_media: int) -> Script:
    title = ""
    scenes = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#") and not title and not scenes:
            title = line.lstrip("#").strip()
            continue
        m = _LINE.match(line)
        if not m:
            continue
        media = [int(x) - 1 for x in re.findall(r"\d+", m.group("m") or "")]
        scenes.append(Scene(m.group("n").strip(), (m.group("e") or "").strip(),
                            [x for x in media if 0 <= x < n_media]))
    base = template_script(info, n_media)
    sc = Script(title or base.title, scenes, base.hashtags, base.post_caption, "manual")
    sc.fill_missing_media(n_media)
    return sc


# ---------------------------------------------------------------- 템플릿

def _hashtags(info: ReviewInfo) -> list[str]:
    name_tag = re.sub(r"[^\w가-힣]", "", info.name)
    base = {
        "food": ["#맛집", "#먹스타그램", "#음식리뷰", "#내돈내산", "#맛스타그램"],
        "product": ["#제품리뷰", "#내돈내산", "#추천템", "#리뷰", "#살림템"],
        "goods": ["#굿즈", "#언박싱", "#굿즈리뷰", "#덕질", "#추천템"],
        "etc": ["#리뷰", "#내돈내산", "#추천", "#솔직후기"],
    }[info.category]
    tags = ([f"#{name_tag}"] if name_tag else []) + base + ["#릴스", "#reels"]
    if info.sponsored:
        tags = ["#광고", "#협찬"] + [t for t in tags if t != "#내돈내산"]
    seen, out = set(), []
    for t in tags:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def template_script(info: ReviewInfo, n_media: int) -> Script:
    name = info.name or {"food": "이 메뉴", "goods": "이 굿즈"}.get(info.category, "이 제품")
    energetic = info.tone == "energetic"
    honest = info.tone == "honest"
    scenes: list[Scene] = []

    hook = {
        "food": f"{name}, 직접 먹어봤어요!" if not energetic else f"요즘 난리 난 {name}, 드디어 먹어봤습니다!",
        "product": f"{name}, 직접 써본 솔직 후기!" if not energetic else f"{name}, 진짜 살 만할까? 바로 알려드릴게요!",
        "goods": f"{name} 언박싱 해볼게요!" if not energetic else f"기다리던 {name}, 드디어 왔다!",
        "etc": f"{name}, 솔직하게 리뷰해 볼게요.",
    }[info.category]
    if honest:
        hook = f"{name}, 광고 아니고 솔직하게 말할게요." if not info.sponsored else f"{name}, 협찬이지만 솔직하게 말할게요."
    scenes.append(Scene(hook, "솔직 후기" if honest else ""))

    if info.price:
        scenes.append(Scene(f"가격은 {info.price}이에요.", info.price))

    joiners = ["일단 ", "그리고 ", "특히 ", "또 "]
    for i, pro in enumerate(info.pros[:4]):
        p = pro.rstrip(".! ")
        scenes.append(Scene(f"{joiners[i % len(joiners)]}{p}!" if energetic else f"{joiners[i % len(joiners)]}{p}.",
                            p if len(p) <= 12 else ""))

    if info.cons:
        c = ", 그리고 ".join(x.rstrip(".! ") for x in info.cons[:2])
        scenes.append(Scene(f"다만, {c}.", "아쉬운 점"))

    verdict = info.verdict.rstrip(".! ")
    if info.rating is not None:
        r = f"{info.rating:g}"
        line = f"제 별점은 5점 만점에 {r}점!" + (f" {verdict}." if verdict else "")
        scenes.append(Scene(line, f"별점 {r} / 5"))
    elif verdict:
        scenes.append(Scene(f"한 줄 평, {verdict}.", "한 줄 평"))

    scenes.append(Scene("도움 됐다면 저장하고 팔로우해 주세요!" if not honest else "참고 되셨으면 저장해 두세요."))

    title = {
        "food": f"{name} 솔직 후기",
        "product": f"{name} 내돈내산 리뷰" if not info.sponsored else f"{name} 리뷰",
        "goods": f"{name} 언박싱",
        "etc": f"{name} 리뷰",
    }[info.category]

    lines = [f"{name} 솔직 리뷰 남겨요."]
    if info.price:
        lines.append(f"가격: {info.price}")
    if info.pros:
        lines.append("좋았던 점: " + ", ".join(info.pros[:4]))
    if info.cons:
        lines.append("아쉬운 점: " + ", ".join(info.cons[:3]))
    if info.rating is not None:
        lines.append(f"별점: {info.rating:g} / 5")
    if info.verdict:
        lines.append(f"한 줄 평: {info.verdict}")
    if info.sponsored:
        lines.insert(0, "[광고] 제품을 제공받아 작성한 솔직 리뷰입니다.")

    sc = Script(title, scenes, _hashtags(info), "\n".join(lines), "template")
    sc.fill_missing_media(n_media)
    return sc


# ---------------------------------------------------------------- Claude

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "narration": {"type": "string"},
                    "speak": {"type": "string"},
                    "emphasis": {"type": "string"},
                    "cuts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"media": {"type": "integer"}, "at": {"type": ["number", "null"]}},
                            "required": ["media", "at"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["narration", "speak", "emphasis", "cuts"],
                "additionalProperties": False,
            },
        },
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "post_caption": {"type": "string"},
    },
    "required": ["title", "scenes", "hashtags", "post_caption"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """당신은 한국어 인스타그램 릴스 리뷰 영상의 작가 겸 편집자입니다.
사용자가 찍은 사진·영상과 리뷰 정보를 보고, AI 음성으로 읽을 내레이션과 그때 보여 줄 화면을 정합니다.

내레이션
- 처음부터 끝까지 한 사람이 이어서 말하는 한 편의 이야기입니다. 장면은 화면이 바뀌는 자리일 뿐이니, 앞 장면에서 이어지게 씁니다.
- 첫 장면은 2초 안에 시선을 잡습니다 (결론 먼저, 질문, 반전). 인사말로 시작하지 않습니다.
- 친구에게 말하듯 짧은 구어체로, 장면마다 한 문장(대략 10~35자)입니다. 같은 말끝(~예요, ~해요)이 세 번 이어지지 않게 섞습니다.
- 전체 분량은 지정된 음절 수의 90~100%로 맞춥니다. 넘으면 영상이 목표보다 길어집니다.
- 화면에 보이는 것과 사용자가 준 정보만 말합니다. 가격, 성분, 효능, 수치를 지어내지 않습니다.
- 마지막 장면은 저장·팔로우·댓글로 이끄는 짧은 마무리입니다.

화면 (cuts)
- 장면마다 보여 줄 미디어를 1~3개, 보여 줄 순서대로 넣습니다. media 는 미디어 번호(0부터)입니다.
- 영상은 시각(초)이 적힌 장면 모음으로 드립니다. 그 말을 하는 동안 보이면 가장 좋은 순간의 시각을 at 에 적습니다. 사진이거나 어디든 괜찮으면 null 입니다.
- 말하는 내용이 화면에 보여야 합니다 (치즈 이야기에는 치즈가 늘어나는 순간). 같은 순간을 두 번 쓰지 않습니다.
- 눈길을 가장 끄는 화면을 첫 장면에 두고, 쓸 만한 미디어는 한 번 이상 씁니다. '흔들림', '흐림' 이 적힌 미디어는 빼도 됩니다.

나머지
- speak 는 자막과 읽는 소리가 달라야 할 때만 씁니다 (자막 "16:10" → speak "십육 대 십"). 같으면 빈 문자열입니다.
- emphasis 는 화면에 크게 띄울 6~12자 강조 문구입니다. 꼭 필요한 장면 두세 곳에만 쓰고 나머지는 빈 문자열입니다. 이모지는 넣지 않습니다.
- title 은 화면 위에 떠 있을 14자 안팎의 제목입니다.
- hashtags 는 8~12개이고 '#' 으로 시작합니다. post_caption 은 게시글 본문(3~6줄, 이모지 가능)입니다.
- 협찬·광고 리뷰면 post_caption 첫 줄에 [광고] 를 적고 hashtags 에 #광고 를 넣습니다."""

SYLLABLES = 5.3                # 1초에 말하는 음절 수 (문장 사이 쉼까지 합친 실제 값, 말 속도 +10% 기준)
_MOST_IMAGES = 40


def _b64(path) -> str:
    return base64.standard_b64encode(path.read_bytes()).decode("ascii")


def _pictures(m: Media) -> list:
    """Claude 에게 보여 줄 그림: 영상은 시각이 적힌 장면 모음 한 장, 사진은 그대로."""
    sheet = m.preview.parent / f"m{m.index:02d}_sheet.jpg" if m.kind == "video" and m.preview else None
    return [sheet] if sheet and sheet.exists() else m.keyframes[: 3 if m.kind == "video" else 1]


def _ask(client, model: str, content: list[dict], log=print) -> dict:
    """대본을 받아 온다. 드물게 형식에 맞지 않는 답이 오면 한 번 더 묻는다."""
    for attempt in range(2):
        resp = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM_PROMPT,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCRIPT_SCHEMA}},
            messages=[{"role": "user", "content": content}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude 가 이 요청의 대본 작성을 거절했습니다.")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError("대본 응답이 너무 길어 잘렸습니다.")
        if resp.stop_reason != "schema_enforcement_failed":
            text = [b.text for b in resp.content if b.type == "text"]
            if text:
                return json.loads(text[-1])
        if attempt == 0:
            log("대본이 정해진 형식에 맞지 않아 한 번 더 부탁합니다…")
    raise RuntimeError("Claude 가 정해진 형식의 대본을 돌려주지 못했습니다.")


def claude_script(info: ReviewInfo, media: list[Media], model: str = DEFAULT_MODEL, log=print) -> Script:
    import anthropic

    content: list[dict] = []
    shown = 0
    for m in media:
        content.append({"type": "text", "text": f"[미디어 {m.index}] {m.describe()}"})
        for pic in _pictures(m):
            if shown < _MOST_IMAGES:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _b64(pic)}})
                shown += 1
            else:
                content.append({"type": "text", "text": "(그림이 많아 생략함)"})
    if len(media) > _MOST_IMAGES:
        log(f"사진·영상이 많아 앞의 {_MOST_IMAGES}개만 Claude 에게 보여 줍니다.")

    facts = {
        "상품명": info.name or "(미입력)",
        "종류": CATEGORIES.get(info.category, info.category),
        "가격": info.price or "(미입력 - 언급하지 말 것)",
        "별점(5점 만점)": info.rating if info.rating is not None else "(미입력 - 언급하지 말 것)",
        "좋았던 점": info.pros or "(미입력)",
        "아쉬운 점": info.cons or "(미입력)",
        "한줄평": info.verdict or "(미입력)",
        "말투": TONES.get(info.tone, info.tone),
        "협찬/광고 여부": "협찬/광고" if info.sponsored else "내돈내산(직접 구매)",
        "추가 메모": info.notes or "",
        "목표 영상 길이(초)": info.target_seconds,
        "내레이션 전체 음절 수": round((info.target_seconds - 0.7) * SYLLABLES),
        "미디어 개수": len(media),
    }
    content.append({
        "type": "text",
        "text": "리뷰 정보:\n" + json.dumps(facts, ensure_ascii=False, indent=2) + "\n\n위 미디어와 정보로 릴스 대본을 만들어 주세요.",
    })

    log(f"Claude({model}) 로 대본 생성 중…")
    sc = Script.from_dict(from_claude(_ask(anthropic.Anthropic(), model, content, log), media), len(media))
    if not sc.scenes:
        raise RuntimeError("Claude 가 빈 대본을 돌려주었습니다.")
    if info.sponsored and "#광고" not in sc.hashtags:
        sc.hashtags.insert(0, "#광고")
    return sc


def from_claude(d: dict, media: list[Media]) -> dict:
    """Claude 가 고른 컷(cuts)을 대본 형식(media + hints)으로 옮긴다."""
    scenes = []
    for s in d.get("scenes", []):
        cuts = [c for c in s.get("cuts", []) if 0 <= c["media"] < len(media)]
        near = [{"media": c["media"], "near": round(float(c["at"]), 2)} for c in cuts
                if c.get("at") is not None and media[c["media"]].kind == "video" and 0 <= c["at"] <= media[c["media"]].duration + 0.5]
        speak = "" if s.get("speak", "").strip() == s["narration"].strip() else s.get("speak", "")
        scenes.append({"narration": s["narration"], "speak": speak, "emphasis": s["emphasis"],
                       "media": list(dict.fromkeys(c["media"] for c in cuts)), "hints": near})
    return {**d, "scenes": scenes, "source": "claude"}


def _why_not(e: Exception) -> str:
    """Claude 를 쓰지 못한 이유를 사용자가 바로 고칠 수 있는 말로."""
    import anthropic

    if isinstance(e, anthropic.AuthenticationError) or (isinstance(e, TypeError) and "authentication" in str(e)):
        return "Claude API 키(ANTHROPIC_API_KEY)가 없거나 올바르지 않음"
    if isinstance(e, anthropic.PermissionDeniedError):
        return "이 API 키로는 쓸 수 없는 모델이거나 권한이 없음"
    if isinstance(e, anthropic.RateLimitError):
        return "Claude 사용 한도를 잠시 넘음 (잠시 뒤 다시 시도)"
    if isinstance(e, anthropic.APIConnectionError):
        return "Claude 서버에 연결하지 못함 (인터넷 확인)"
    if isinstance(e, anthropic.APIStatusError):
        body = e.body if isinstance(e.body, dict) else {}
        said = (body.get("error") or {}).get("message") or e.message
        return f"Claude 서버 오류 {e.status_code}: {said[:160]}"
    return str(e)[:160] or e.__class__.__name__


def generate_script(info: ReviewInfo, media: list[Media], mode: str = "auto", model: str = DEFAULT_MODEL,
                    log=print) -> Script:
    if mode in ("auto", "claude"):
        if importlib.util.find_spec("anthropic") is None:
            reason = "anthropic 패키지가 설치되어 있지 않음"
        else:
            try:
                return claude_script(info, media, model, log)
            except Exception as e:                         # 어떤 문제든 영상은 만들어지게 템플릿으로 넘어간다
                reason = _why_not(e)
        if mode == "claude":
            raise RuntimeError(f"Claude 대본을 만들지 못했습니다 - {reason}")
        log(f"Claude 대본을 만들지 못했습니다({reason}) → 템플릿 대본을 사용합니다.")
    return template_script(info, len(media))
