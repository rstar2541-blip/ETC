"""리뷰 대본 만들기.

- claude  : 사진/영상 대표 프레임 + 리뷰 정보를 Claude 에게 보여주고 장면별 대본(JSON) 생성
- template: API 키 없이 입력한 정보로 대본 자동 구성
- 직접 입력: 한 줄 = 한 장면  (예: "[2] 겉은 바삭, 속은 촉촉해요 | 겉바속촉")
"""

from __future__ import annotations

import base64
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
            scenes.append(Scene(narr, str(s.get("emphasis") or "").strip(), media,
                                str(s.get("speak") or "").strip()))
        sc = cls(
            title=str(d.get("title") or "").strip(),
            scenes=scenes,
            hashtags=[h if h.startswith("#") else f"#{h}" for h in (str(x).strip() for x in d.get("hashtags", [])) if h],
            post_caption=str(d.get("post_caption") or "").strip(),
            source=str(d.get("source") or "edited"),
        )
        sc.fill_missing_media(n_media)
        return sc

    def fill_missing_media(self, n_media: int) -> None:
        """미디어가 지정되지 않은 장면에 순서대로 배정하고, 안 쓰인 미디어도 끼워 넣는다."""
        if n_media == 0 or not self.scenes:
            return
        used = {m for s in self.scenes for m in s.media}
        unused = [i for i in range(n_media) if i not in used]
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
                    "emphasis": {"type": "string"},
                    "media": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["narration", "emphasis", "media"],
                "additionalProperties": False,
            },
        },
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "post_caption": {"type": "string"},
    },
    "required": ["title", "scenes", "hashtags", "post_caption"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """당신은 한국어 인스타그램 릴스 리뷰 영상 대본 작가입니다.
사용자가 올린 사진·영상 프레임과 리뷰 정보를 보고, AI 음성으로 읽을 장면별 내레이션을 씁니다.

원칙
- 첫 장면은 2초 안에 시선을 잡는 훅(질문, 반전, 결론 먼저 등)으로 시작합니다.
- 내레이션은 말하듯 자연스러운 구어체, 장면당 한두 문장(대략 10~35자)으로 짧게 씁니다.
- 전체 분량은 지정된 목표 길이에 맞춥니다. 한국어 음성은 1초에 약 7음절을 읽습니다.
- 사진에 보이는 것과 사용자가 준 정보만 말합니다. 가격, 성분, 효능, 수치 등을 지어내지 않습니다.
- 숫자와 단위는 읽기 쉽게 씁니다 (예: "만 이천구백 원" 대신 "12,900원" 그대로 두어도 됩니다).
- emphasis 는 화면에 크게 띄울 6~12자 강조 문구입니다. 필요한 장면에만 쓰고 나머지는 빈 문자열로 둡니다. 이모지는 넣지 않습니다.
- media 에는 그 장면에 보여줄 미디어 번호(0부터)를 1~3개 넣습니다. 가장 먹음직스럽거나 눈길을 끄는 미디어를 첫 장면에 두고, 모든 미디어를 최소 한 번씩 사용합니다.
- 마지막 장면은 저장·팔로우·댓글 유도 같은 짧은 마무리입니다.
- 협찬/광고 리뷰면 post_caption 첫 줄에 [광고] 표기를 넣고 해시태그에 #광고 를 포함합니다.
- title 은 화면 상단에 계속 떠 있을 14자 안팎의 제목입니다.
- hashtags 는 8~12개, '#' 으로 시작합니다. post_caption 은 게시글 본문(3~6줄, 이모지 허용)입니다."""


def _b64(path) -> str:
    return base64.standard_b64encode(path.read_bytes()).decode("ascii")


def claude_script(info: ReviewInfo, media: list[Media], model: str = DEFAULT_MODEL, log=print) -> Script:
    import anthropic

    content: list[dict] = []
    budget = 20  # 이미지 최대 개수
    per_video = 3 if len(media) <= 6 else 1
    for m in media:
        content.append({"type": "text", "text": f"[미디어 {m.index}] {m.describe()}"})
        frames = m.keyframes[: (per_video if m.kind == "video" else 1)]
        for kp in frames:
            if budget <= 0:
                break
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _b64(kp)}})
            budget -= 1

    facts = {
        "상품명": info.name or "(미입력)",
        "종류": CATEGORIES.get(info.category, info.category),
        "가격": info.price or "(미입력 - 언급하지 말 것)",
        "별점(5점 만점)": info.rating if info.rating is not None else "(미입력)",
        "좋았던 점": info.pros or "(미입력)",
        "아쉬운 점": info.cons or "(미입력)",
        "한줄평": info.verdict or "(미입력)",
        "말투": TONES.get(info.tone, info.tone),
        "협찬/광고 여부": "협찬/광고" if info.sponsored else "내돈내산(직접 구매)",
        "추가 메모": info.notes or "",
        "목표 영상 길이(초)": info.target_seconds,
        "미디어 개수": len(media),
    }
    content.append({
        "type": "text",
        "text": "리뷰 정보:\n" + json.dumps(facts, ensure_ascii=False, indent=2)
        + "\n\n위 미디어와 정보로 릴스 대본을 JSON 으로 작성해 주세요.",
    })

    client = anthropic.Anthropic()
    log(f"Claude({model}) 로 대본 생성 중…")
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
    text = next((b.text for b in resp.content if b.type == "text"), "")
    data = json.loads(text)
    data["source"] = "claude"
    sc = Script.from_dict(data, len(media))
    if not sc.scenes:
        raise RuntimeError("Claude 가 빈 대본을 돌려주었습니다.")
    if info.sponsored and "#광고" not in sc.hashtags:
        sc.hashtags.insert(0, "#광고")
    return sc


def generate_script(info: ReviewInfo, media: list[Media], mode: str = "auto", model: str = DEFAULT_MODEL,
                    log=print) -> Script:
    if mode in ("auto", "claude"):
        try:
            return claude_script(info, media, model, log)
        except ImportError:
            reason = "anthropic 패키지가 설치되어 있지 않음"
        except Exception as e:
            name = e.__class__.__name__
            text = str(e).lower()
            if name == "AuthenticationError" or "api_key" in text or "authentication" in text:
                reason = "Claude API 키(ANTHROPIC_API_KEY)가 없거나 올바르지 않음"
            else:
                reason = f"{name}: {str(e)[:120]}"
        if mode == "claude":
            raise RuntimeError(f"Claude 대본 생성 불가 - {reason}")
        log(f"Claude 대본 생성 불가({reason}) → 템플릿 대본을 사용합니다.")
    return template_script(info, len(media))
