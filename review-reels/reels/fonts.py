"""자막용 한글 폰트 찾기 / 내려받기.

우선순위
1) review-reels/fonts/ 폴더에 있는 Pretendard-ExtraBold.otf
2) 처음 실행 시 GitHub 에서 Pretendard(OFL 라이선스) 자동 다운로드
3) 시스템 한글 폰트(맑은 고딕, Apple SD 고딕 Neo, Noto Sans CJK 등)
"""

from __future__ import annotations

import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
PRETENDARD_FILE = "Pretendard-ExtraBold.otf"
PRETENDARD_FAMILY = "Pretendard ExtraBold"
PRETENDARD_URL = (
    "https://raw.githubusercontent.com/orioncactus/pretendard/main/"
    "packages/pretendard/dist/public/static/Pretendard-ExtraBold.otf"
)

SYSTEM_FONTS = [
    (Path("C:/Windows/Fonts/malgunbd.ttf"), "Malgun Gothic"),
    (Path("C:/Windows/Fonts/malgun.ttf"), "Malgun Gothic"),
    (Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"), "Apple SD Gothic Neo"),
    (Path("/Library/Fonts/AppleGothic.ttf"), "AppleGothic"),
    (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"), "Noto Sans CJK KR"),
    (Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"), "NanumGothic"),
]


@dataclass
class Font:
    file: Path
    family: str


def _download_pretendard(log) -> Path | None:
    target = FONT_DIR / PRETENDARD_FILE
    try:
        FONT_DIR.mkdir(parents=True, exist_ok=True)
        log("자막 폰트(Pretendard)를 내려받는 중… (처음 한 번만)")
        tmp = target.with_suffix(".part")
        with urllib.request.urlopen(PRETENDARD_URL, timeout=30) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        if tmp.stat().st_size < 100_000:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(target)
        return target
    except Exception as e:  # 네트워크가 없거나 막힌 경우 시스템 폰트로 넘어감
        log(f"폰트 다운로드 실패({e.__class__.__name__}) → 시스템 한글 폰트를 사용합니다.")
        return None


def _fc_match() -> Font | None:
    if shutil.which("fc-match") is None:
        return None
    try:
        out = subprocess.run(
            ["fc-match", "-f", "%{family[0]}|%{file}", ":lang=ko:weight=bold"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except Exception:
        return None
    if "|" in out:
        family, file = out.split("|", 1)
        p = Path(file)
        if p.exists():
            return Font(p, family)
    return None


def find_font(log=print, allow_download: bool = True) -> Font:
    local = FONT_DIR / PRETENDARD_FILE
    if local.exists():
        return Font(local, PRETENDARD_FAMILY)
    if allow_download:
        got = _download_pretendard(log)
        if got:
            return Font(got, PRETENDARD_FAMILY)
    for path, family in SYSTEM_FONTS:
        if path.exists():
            return Font(path, family)
    fc = _fc_match()
    if fc:
        return fc
    raise RuntimeError(
        "한글 폰트를 찾지 못했습니다. review-reels/fonts/ 폴더에 Pretendard-ExtraBold.otf 를 넣어 주세요.\n"
        f"다운로드: {PRETENDARD_URL}"
    )
