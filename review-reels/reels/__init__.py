"""리뷰 릴스 메이커: 사진·영상 → 자막 + AI 음성 + 자동 편집 릴스."""

from .config import Options, ReviewInfo

__all__ = ["Options", "ReviewInfo", "Project"]


def __getattr__(name: str):  # Project 는 쓸 때 불러온다 (작은 도구만 쓸 때 빠르게)
    if name == "Project":
        from .pipeline import Project

        return Project
    raise AttributeError(name)
