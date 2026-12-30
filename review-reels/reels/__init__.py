"""리뷰 릴스 메이커: 사진·영상 → 자막 + AI 음성 + 자동 편집 릴스."""

import sys

from .config import Options, ReviewInfo

for _out in (sys.stdout, sys.stderr):                     # 한글 윈도우에서 기록을 다른 프로그램이 받을 때(cp949) ✅ 같은 글자에 멈추거나 깨지지 않게
    if hasattr(_out, "reconfigure") and not _out.isatty() and (_out.encoding or "").lower() not in ("utf-8", "utf8"):
        _out.reconfigure(encoding="utf-8", errors="replace")

__all__ = ["Options", "ReviewInfo", "Project"]


def __getattr__(name: str):  # Project 는 쓸 때 불러온다 (작은 도구만 쓸 때 빠르게)
    if name == "Project":
        from .pipeline import Project

        return Project
    raise AttributeError(name)
