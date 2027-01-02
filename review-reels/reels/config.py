"""공통 설정값과 입력 데이터 구조."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

# 인스타그램 릴스 규격 (기본 화면). 16:9 는 Canvas 로 따로 만든다.
W, H, FPS = 1080, 1920, 30


def even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


@dataclass(frozen=True)
class Canvas:
    """출력 화면 크기. layout 은 자막·제목 배치 기준(9:16 / 16:9), w·h 는 실제 렌더 크기(초안이면 절반)."""

    w: int = W
    h: int = H
    layout: str = "9:16"

    @property
    def vertical(self) -> bool:
        return self.layout == "9:16"

    @property
    def aspect(self) -> float:
        return self.w / self.h

    @property
    def full(self) -> "Canvas":
        """자막 좌표계(PlayRes)로 쓰는 원래 크기."""
        return CANVASES[self.layout]

    def scaled(self, k: float) -> "Canvas":
        return Canvas(even(self.w * k), even(self.h * k), self.layout)

    @property
    def suffix(self) -> str:
        """결과 파일 이름 꼬리표. 9:16 은 기존 이름(reel.mp4) 그대로."""
        return "" if self.vertical else "_16x9"


CANVASES = {"9:16": Canvas(1080, 1920, "9:16"), "16:9": Canvas(1920, 1080, "16:9")}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp"}

# edge-tts 무료 한국어 신경망 음성
VOICES = {
    "female": "ko-KR-SunHiNeural",
    "male": "ko-KR-InJoonNeural",
    "male2": "ko-KR-HyunsuMultilingualNeural",
}

CATEGORIES = {"food": "음식", "product": "제품", "goods": "굿즈", "etc": "기타"}
TONES = {"friendly": "친근하게", "honest": "솔직담백", "energetic": "텐션 업"}

MODES = {"auto": "알아서", "review": "리뷰 (대본 + AI 음성)", "talk": "말하는 영상 컷편집", "montage": "몽타주", "shorts": "쇼츠 여러 개"}

DEFAULT_MODEL = "claude-opus-5-6"      # 대본을 쓰는 Claude (바꾸려면 Options.model)


@dataclass
class ReviewInfo:
    """사용자가 입력하는 리뷰 정보."""

    name: str = ""
    category: str = "product"
    price: str = ""
    rating: float | None = None
    pros: list[str] = field(default_factory=list)
    cons: list[str] = field(default_factory=list)
    verdict: str = ""
    tone: str = "friendly"
    notes: str = ""
    sponsored: bool = False
    target_seconds: int = 30

    @classmethod
    def from_dict(cls, d: dict) -> "ReviewInfo":
        def lines(v):
            if isinstance(v, list):
                return [str(x).strip() for x in v if str(x).strip()]
            return [s.strip(" -•\t") for s in str(v or "").splitlines() if s.strip(" -•\t")]

        rating = d.get("rating")
        try:
            rating = float(rating) if rating not in (None, "") else None
        except (TypeError, ValueError):
            rating = None
        try:
            target = int(d.get("target_seconds") or 30)
        except (TypeError, ValueError):
            target = 30
        return cls(
            name=str(d.get("name") or "").strip(),
            category=d.get("category") if d.get("category") in CATEGORIES else "product",
            price=str(d.get("price") or "").strip(),
            rating=rating,
            pros=lines(d.get("pros")),
            cons=lines(d.get("cons")),
            verdict=str(d.get("verdict") or "").strip(),
            tone=d.get("tone") if d.get("tone") in TONES else "friendly",
            notes=str(d.get("notes") or "").strip(),
            sponsored=str(d.get("sponsored")).lower() in ("1", "true", "on", "yes"),
            target_seconds=max(10, min(90, target)),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Options:
    """영상 렌더링 옵션."""

    voice: str = VOICES["female"]
    rate: int = 10                 # 말 속도 % (-20 ~ +40)
    tts: str = "auto"              # auto | edge | gtts | none
    frame_mode: str = "auto"       # auto | fill | fit
    transition: str = "mix"        # mix | fade | slide | none
    subtitle_style: str = "highlight"  # highlight | plain | off
    show_title: bool = True
    original_audio: float = 0.0   # 원본 영상 소리 볼륨 0~1
    bgm: str | None = None         # 배경음악 파일 경로
    bgm_volume: float = 0.18
    voice_dir: str | None = None   # 장면별 외부 음성 파일 폴더 (01.mp3, 02.wav …)
    script_mode: str = "auto"      # auto | claude | template
    model: str = DEFAULT_MODEL
    fit_seconds: float = 0.0       # >0 이면 이 길이(초)에 맞춰 목소리·쉼·영상 배속을 조절
    aspect: str = "9:16"           # 9:16 | 16:9 | both (같은 대본으로 세로·가로 둘 다)
    quality: str = "final"         # final (crf 18 slow) | draft (절반 크기 빠른 미리보기)
    cover_at: float = 0.0          # 표지로 쓸 시점(초). 0 = 첫 프레임(제목이 바로 보임)
    jcut: float = 0.0              # 다음 장면 목소리를 화면 전환보다 이만큼(초) 먼저 시작 (J컷, 0~0.4)
    align: str = "auto"            # 단어 타이밍이 없는 음성: auto(whisper→음성구간) | whisper | energy | off
    voice_clean: str = "auto"      # 외부 음성 정리(잡음 제거→긴 무음 줄이기→음량 맞추기): auto | on | off
    look: str = "none"             # 색감 통일: none | natural | warm | cool | vivid | film | mono
    lut: str | None = None         # .cube LUT 파일 (look 보다 우선)
    watermark: str = ""            # 모든 화면에 넣을 글자(@아이디) 또는 PNG 경로
    outro: str = "off"             # 엔딩 카드(모션 그래픽): off | on(내장) | remotion
    outro_seconds: float = 2.2
    outro_cta: str = "저장하고 팔로우"
    stabilize: str = "auto"        # 손떨림 보정: auto | off
    match: str = "auto"            # 다른 컷보다 눈에 띄게 어둡거나 밝은 컷만 살짝 맞춤: auto | off
    prints: str = "auto"           # 앨범을 찍은 사진은 펴고, 네컷 사진은 칸마다 나누기 (리뷰 제외): auto | off
    wan: str = "auto"              # 사진 컷을 Wan 2.2 로 입체로 움직이기: auto(설치돼 있으면) | off(확대·이동만)
    # ---- 자동 편집 (auto_edit.py · 폴더 · 웹 화면)
    mode: str = "auto"             # auto(소재를 보고 정함) | review(대본+AI 음성) | talk(말하는 영상 컷편집) | montage | shorts
    title: str = ""                # 화면 제목. 비우면 알아서 정한다
    pace: str = "natural"          # 말 사이 쉼: calm | natural | fast | none(쉼은 그대로)
    fillers: bool = True           # 군말('음…')과 다시 말한 부분 빼기
    style: str = "auto"            # 몽타주: auto | beat(음악 박자) | live(노래·공연 소리) | natural(현장음)
    sound: str = "auto"            # 몽타주의 현장 소리: auto(살림) | off
    turn: str = ""                 # 옆으로 누운 영상·사진 세우기: "90"(전부) 또는 "1:90, 3:270"(소재 번호:시계 방향 각도)
    count: int = 5                 # 쇼츠 개수
    words: str = ""                # 영상에 나오는 이름·상품명 (쉼표로 나눔). 받아쓰기와 자막 표기를 이대로 맞춘다

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        o = cls()
        voice = d.get("voice")
        if voice in VOICES:
            o.voice = VOICES[voice]
        elif isinstance(voice, str) and voice.startswith("ko-KR-"):
            o.voice = voice
        for key, cast, lo, hi in (
            ("rate", int, -30, 50),
            ("original_audio", float, 0.0, 1.0),
            ("bgm_volume", float, 0.0, 1.0),
            ("fit_seconds", float, 0.0, 600.0),
            ("count", int, 1, 40),
            ("cover_at", float, 0.0, 600.0),
            ("jcut", float, 0.0, 0.4),
            ("outro_seconds", float, 1.2, 5.0),
        ):
            if d.get(key) not in (None, ""):
                try:
                    setattr(o, key, max(lo, min(hi, cast(float(d[key])))))
                except (TypeError, ValueError):
                    pass
        for key, allowed in (
            ("tts", {"auto", "edge", "gtts", "none"}),
            ("frame_mode", {"auto", "fill", "fit"}),
            ("transition", {"mix", "fade", "slide", "none"}),
            ("subtitle_style", {"highlight", "plain", "off"}),
            ("script_mode", {"auto", "claude", "template"}),
            ("aspect", {"9:16", "16:9", "both"}),
            ("quality", {"final", "draft"}),
            ("align", {"auto", "whisper", "energy", "off"}),
            ("voice_clean", {"auto", "on", "off"}),
            ("look", set(LOOKS)),
            ("outro", {"off", "on", "remotion"}),
            ("stabilize", {"auto", "off"}),
            ("match", {"auto", "off"}),
            ("wan", {"auto", "off"}),
            ("prints", {"auto", "off"}),
            ("mode", set(MODES)),
            ("pace", {"calm", "natural", "fast", "none"}),
            ("style", {"auto", "beat", "live", "natural"}),
            ("sound", {"auto", "off"}),
        ):
            if d.get(key) in allowed:
                setattr(o, key, d[key])
        for key in ("lut", "watermark", "outro_cta", "title", "turn", "words"):
            if d.get(key) not in (None, ""):
                setattr(o, key, str(d[key]))
        for key in ("show_title", "fillers"):
            if key in d:
                setattr(o, key, str(d[key]).lower() in ("1", "true", "on", "yes"))
        if d.get("bgm"):
            o.bgm = str(d["bgm"])
        if d.get("voice_dir"):
            o.voice_dir = str(d["voice_dir"])
        if d.get("model"):
            o.model = str(d["model"])
        return o

    def to_dict(self) -> dict:
        return asdict(self)

    def terms(self) -> list[str]:
        """알려 준 이름·상품명 목록."""
        return [t for t in (" ".join(x.split()) for x in re.split(r"[,;/|·\n]+", self.words)) if t]

    def turns(self, n: int) -> dict[int, int]:
        """{소재 번호(0부터): 시계 방향 90도 횟수}"""
        out = {}
        for part in re.split(r"[,;/\s]+", self.turn.strip()):
            m = re.fullmatch(r"(?:(\d+)[:=])?(\d+)", part)
            if m and int(m[2]) % 90 == 0:
                q = int(m[2]) // 90 % 4
                out.update({int(m[1]) - 1: q} if m[1] else {k: q for k in range(n)})
        return {k: q for k, q in out.items() if q}

    def canvases(self) -> list[Canvas]:
        names = ["9:16", "16:9"] if self.aspect == "both" else [self.aspect]
        k = 0.5 if self.quality == "draft" else 1.0
        return [CANVASES[n].scaled(k) for n in names]


# 시리즈 색감 프리셋 (ffmpeg 필터). LUT 파일이 없을 때 모든 영상에 같은 톤을 입힌다.
LOOKS = {
    "none": "",
    "natural": "eq=contrast=1.04:saturation=1.06",
    "warm": "colorbalance=rs=0.05:gs=0.01:bs=-0.05:rm=0.03:bm=-0.03,eq=saturation=1.08",
    "cool": "colorbalance=rs=-0.04:bs=0.05:rm=-0.02:bm=0.03,eq=saturation=1.02",
    "vivid": "eq=contrast=1.08:saturation=1.25,unsharp=5:5:0.4",
    "film": "curves=preset=medium_contrast,colorbalance=rs=0.03:bs=-0.02:rh=0.02:bh=-0.03,eq=saturation=0.92",
    "mono": "hue=s=0,eq=contrast=1.08",
}


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p
