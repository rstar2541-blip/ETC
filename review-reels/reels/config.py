"""공통 설정값과 입력 데이터 구조."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

# 인스타그램 릴스 규격
W, H, FPS = 1080, 1920, 30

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

DEFAULT_MODEL = "claude-opus-5-5"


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
            ("fit_seconds", float, 0.0, 90.0),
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
        ):
            if d.get(key) in allowed:
                setattr(o, key, d[key])
        if "show_title" in d:
            o.show_title = str(d["show_title"]).lower() in ("1", "true", "on", "yes")
        if d.get("bgm"):
            o.bgm = str(d["bgm"])
        if d.get("voice_dir"):
            o.voice_dir = str(d["voice_dir"])
        if d.get("model"):
            o.model = str(d["model"])
        return o

    def to_dict(self) -> dict:
        return asdict(self)


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p
