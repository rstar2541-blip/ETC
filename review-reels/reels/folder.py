"""폴더 하나 = 릴스 하나.  (GitHub 의 reels-inbox/<이름>/ 이나 로컬 폴더)

폴더 안에 넣는 것
  사진·영상          이름 순서대로 사용 (01_..., 02_... 처럼 앞에 번호를 붙이면 편함)
  info.txt          리뷰 정보와 설정 ("키: 값" 한 줄씩, 한국어)
  대본.txt           (선택) 직접 쓴 대본  - 한 줄 = 한 장면, [번호] 대사 | 강조문구
  script.json       (선택) 편집한 대본 JSON
  bgm.mp3           (선택) 배경음악 (이름이 bgm / 배경음악 으로 시작하는 오디오)
  음성/ 또는 voice/  (선택) 장면별 음성 파일 01.mp3, 02.mp3 …
  *.cube            (선택) 색보정 LUT - 모든 영상에 같은 색감
  logo.png 등       (선택) info.txt 의 "워터마크: logo.png" 로 지정한 그림
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import IMAGE_EXTS, VIDEO_EXTS
from .tts import AUDIO_EXTS

INFO_NAMES = ("info.txt", "정보.txt", "info.md")
SCRIPT_TXT_NAMES = ("대본.txt", "script.txt")

# 키 정규화: 공백·밑줄 제거 후 비교
_KEYS = {
    "name": ["상품명", "상품", "이름", "메뉴", "제품명", "name"],
    "category": ["종류", "카테고리", "분류", "category"],
    "price": ["가격", "price"],
    "rating": ["별점", "평점", "점수", "rating"],
    "pros": ["좋았던점", "장점", "좋은점", "pros"],
    "cons": ["아쉬운점", "단점", "아쉬운것", "cons"],
    "verdict": ["한줄평", "총평", "결론", "verdict"],
    "tone": ["말투", "톤", "tone"],
    "sponsored": ["협찬", "광고", "협찬여부", "sponsored"],
    "notes": ["메모", "추가정보", "참고", "notes"],
    "target_seconds": ["길이", "목표길이", "영상길이", "seconds"],
    "voice": ["목소리", "음성", "voice"],
    "rate": ["말속도", "속도", "rate"],
    "frame_mode": ["프레임", "화면", "frame"],
    "transition": ["전환", "전환효과", "transition"],
    "subtitle_style": ["자막", "자막스타일", "subtitles"],
    "original_audio": ["원본소리", "원본음량", "현장음"],
    "bgm_volume": ["배경음악크기", "배경음악볼륨", "bgm볼륨", "bgmvolume"],
    "show_title": ["제목표시", "상단제목"],
    "script_mode": ["대본방식", "대본"],
    "aspect": ["화면비", "화면비율", "비율", "aspect"],
    "quality": ["품질", "렌더품질", "quality"],
    "cover_at": ["표지시점", "표지", "커버"],
    "jcut": ["j컷", "제이컷", "jcut"],
    "align": ["자막정렬", "자막타이밍", "align"],
    "voice_clean": ["음성정리", "녹음정리", "잡음제거"],
    "look": ["색감", "룩", "look"],
    "watermark": ["워터마크", "watermark"],
    "outro": ["엔딩카드", "엔딩", "outro"],
    "outro_seconds": ["엔딩길이", "엔딩카드길이"],
    "outro_cta": ["엔딩문구", "버튼문구"],
}
_LOOKUP = {alias.lower(): key for key, aliases in _KEYS.items() for alias in aliases}

_VALUE_MAP = {
    "category": {"음식": "food", "맛집": "food", "food": "food", "제품": "product", "상품": "product",
                 "product": "product", "굿즈": "goods", "goods": "goods", "기타": "etc", "etc": "etc"},
    "tone": {"친근": "friendly", "friendly": "friendly", "솔직": "honest", "honest": "honest",
             "텐션": "energetic", "신나": "energetic", "energetic": "energetic"},
    "voice": {"여": "female", "선희": "female", "female": "female", "인준": "male", "현수": "male2",
              "male2": "male2", "남": "male", "male": "male"},
    "frame_mode": {"자동": "auto", "auto": "auto", "꽉": "fill", "채우": "fill", "fill": "fill",
                   "전체": "fit", "블러": "fit", "fit": "fit"},
    "transition": {"섞": "mix", "믹스": "mix", "mix": "mix", "페이드": "fade", "fade": "fade",
                   "슬라이드": "slide", "slide": "slide", "없": "none", "컷": "none", "none": "none"},
    "subtitle_style": {"강조": "highlight", "단어": "highlight", "highlight": "highlight", "기본": "plain",
                       "plain": "plain", "없": "off", "off": "off"},
    "script_mode": {"자동": "auto", "auto": "auto", "claude": "claude", "클로드": "claude",
                    "템플릿": "template", "template": "template"},
    "aspect": {"둘": "both", "모두": "both", "같이": "both", "both": "both", "16:9": "16:9", "가로": "16:9",
               "유튜브": "16:9", "9:16": "9:16", "세로": "9:16", "릴스": "9:16"},
    "quality": {"초안": "draft", "미리": "draft", "draft": "draft", "최종": "final", "본편": "final", "final": "final"},
    "align": {"whisper": "whisper", "위스퍼": "whisper", "음성": "energy", "구간": "energy", "energy": "energy",
              "끄": "off", "끔": "off", "off": "off", "자동": "auto", "auto": "auto"},
    "voice_clean": {"끄": "off", "끔": "off", "off": "off", "아니": "off", "없": "off", "자동": "auto",
                    "auto": "auto", "켜": "on", "항상": "on", "on": "on", "예": "on"},
    "look": {"없": "none", "기본": "none", "none": "none", "자연": "natural", "natural": "natural",
             "따뜻": "warm", "warm": "warm", "차갑": "cool", "차가": "cool", "시원": "cool", "cool": "cool",
             "선명": "vivid", "쨍": "vivid", "vivid": "vivid", "필름": "film", "film": "film",
             "흑백": "mono", "mono": "mono"},
}
_YES = ("예", "네", "y", "yes", "true", "o", "1", "on", "있", "맞", "협찬", "광고", "제공", "표시", "보이")
_NO_ANYWHERE = ("아니", "아님", "없", "안 ", "숨", "no", "false")
_NO_EXACT = ("n", "x", "0", "off", "안")


def _map(kind: str, value: str) -> str | None:
    v = value.strip().lower()
    for word, mapped in _VALUE_MAP[kind].items():
        if word in v:
            return mapped
    return None


def _yes(value: str) -> bool:
    v = value.strip().lower()
    if v in _NO_EXACT or any(n in v for n in _NO_ANYWHERE):
        return False
    return any(v.startswith(y) for y in _YES)


def _num(value: str) -> float | None:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", value)
    return float(m.group()) if m else None


def parse_info_text(text: str) -> tuple[dict, dict, list[str]]:
    """info.txt → (ReviewInfo 용 dict, Options 용 dict, 경고 목록)."""
    info: dict = {"pros": [], "cons": []}
    opts: dict = {}
    warnings: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("-*• ").strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        m = re.match(r"^([^:=：]+)[:=：]\s*(.*)$", line)
        if not m:
            continue
        key = _LOOKUP.get(re.sub(r"[\s_\-()]", "", m.group(1)).lower())
        val = re.sub(r"(^|\s+)#.*$", "", m.group(2)).strip()  # 줄 끝 # 설명 제거 (값 없이 설명만 있는 줄 포함)
        if not key:
            warnings.append(f"알 수 없는 항목은 건너뜀: {m.group(1).strip()}")
            continue
        if not val:
            continue
        if key in ("pros", "cons"):
            info[key] += [x.strip() for x in re.split(r"\s*[/|;]\s*", val) if x.strip()]
        elif key in ("name", "price", "verdict", "notes"):
            info[key] = val
        elif key in ("category", "tone"):
            mapped = _map(key, val)
            if mapped:
                info[key] = mapped
            else:
                warnings.append(f"{m.group(1).strip()} 값을 이해하지 못함: {val}")
        elif key == "rating":
            info["rating"] = _num(val)
        elif key == "target_seconds":
            n = _num(val)
            if n:
                info["target_seconds"] = int(n)
        elif key == "sponsored":
            info["sponsored"] = _yes(val)
        elif key in ("voice", "frame_mode", "transition", "subtitle_style", "script_mode"):
            mapped = _map(key, val)
            if mapped:
                opts[key] = mapped
            else:
                warnings.append(f"{m.group(1).strip()} 값을 이해하지 못함: {val}")
        elif key == "rate":
            n = _num(val)
            if n is not None:
                opts["rate"] = int(n)
        elif key in ("original_audio", "bgm_volume"):
            n = _num(val)
            if n is not None:
                opts[key] = n / 100.0 if n > 1 else n
        elif key == "show_title":
            opts["show_title"] = _yes(val)
        elif key in ("aspect", "quality", "align", "voice_clean", "look"):
            mapped = _map(key, val)
            if mapped:
                opts[key] = mapped
            else:
                warnings.append(f"{m.group(1).strip()} 값을 이해하지 못함: {val}")
        elif key in ("cover_at", "jcut", "outro_seconds"):
            n = _num(val)
            if n is not None:
                opts[key] = n
        elif key in ("watermark", "outro_cta"):
            opts[key] = val
        elif key == "outro":
            v = val.lower()
            opts["outro"] = "remotion" if ("remotion" in v or "리모션" in v) else ("on" if _yes(val) else "off")
    return info, opts, warnings


@dataclass
class FolderProject:
    folder: Path
    media: list[Path]
    info: dict
    options: dict
    script_txt: Path | None = None
    script_json: Path | None = None
    bgm: Path | None = None
    voice_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


def read_folder(folder: Path) -> FolderProject:
    folder = Path(folder)
    files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    media = [p for p in files if p.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS]
    info, opts, warnings = {}, {}, []
    for n in INFO_NAMES:
        if (folder / n).exists():
            info, opts, warnings = parse_info_text((folder / n).read_text(encoding="utf-8-sig"))
            break
    else:
        warnings.append("info.txt 가 없어 폴더 이름을 상품명으로 씁니다.")
    if not info.get("name"):
        info["name"] = re.sub(r"^[\d_\-\s]+", "", folder.name).replace("-", " ").replace("_", " ").strip()

    script_txt = next((folder / n for n in SCRIPT_TXT_NAMES if (folder / n).exists()), None)
    script_json = folder / "script.json" if (folder / "script.json").exists() else None
    bgm = next((p for p in files if p.suffix.lower() in AUDIO_EXTS
                and re.match(r"^(bgm|배경음악|music)", p.stem, re.I)), None)
    voice_dir = next((folder / n for n in ("음성", "voice", "voices") if (folder / n).is_dir()), None)
    lut = next((p for p in files if p.suffix.lower() == ".cube"), None)
    if lut and "lut" not in opts:
        opts["lut"] = str(lut.resolve())
    wm = opts.get("watermark")
    if wm and (folder / wm).is_file():  # 폴더 안 그림 파일 이름이면 경로로 바꾼다
        opts["watermark"] = str((folder / wm).resolve())
        media = [p for p in media if p.name != wm]  # 워터마크 그림은 장면 소재에서 뺀다
    if not media:
        warnings.append("사진·영상이 없습니다.")
    return FolderProject(folder, media, info, opts, script_txt, script_json, bgm, voice_dir, warnings)
