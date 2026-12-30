"""업로드 준비: 렌더 결과(publish.json) → Metricool createScheduledPost 에 넣을 값.

Claude 가 Metricool MCP 로 릴스를 예약할 때 info JSON 을 손으로 쓰지 않고 이 스크립트로 만든다.

  python -m reels.publish metricool --manifest 결과/publish.json \
      --media-url "https://drive.google.com/file/d/…/view" \
      --at 2026-12-01T19:30 --tz Asia/Seoul --mode draft

출력: {"date": "2026-12-01T19:30:00+09:00", "info": "<createScheduledPost 의 info 문자열>", "warnings": [...]}
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30


def _iso_with_offset(local: str, tz: str) -> str:
    dt = datetime.fromisoformat(local)
    try:
        from zoneinfo import ZoneInfo

        return dt.replace(tzinfo=ZoneInfo(tz)).isoformat(timespec="seconds")
    except Exception:  # Windows 에 tzdata 가 없을 때
        return dt.isoformat(timespec="seconds")


def metricool_info(manifest: dict, media_url: str, at: str, tz: str, mode: str = "draft",
                   reel_type: str = "REEL", ai_label: bool | None = None, ig_audio: str | None = None,
                   first_comment: str = "", cover_url: str | None = None,
                   collaborators: list[str] | None = None) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    text = manifest.get("caption", "")
    tags = [t for t in text.split() if t.startswith("#")]
    if len(text) > IG_CAPTION_MAX:
        warnings.append(f"캡션이 {len(text)}자로 인스타 한도({IG_CAPTION_MAX}자)를 넘습니다.")
    if len(tags) > IG_HASHTAG_MAX:
        warnings.append(f"해시태그가 {len(tags)}개로 인스타 한도({IG_HASHTAG_MAX}개)를 넘습니다.")
    if manifest.get("sponsored") and "#광고" not in tags and "#협찬" not in tags:
        warnings.append("협찬 리뷰인데 #광고/#협찬 표기가 없습니다.")

    if ai_label is None:
        ai_label = bool(manifest.get("ai_voice") or manifest.get("ai_motion"))
    ig: dict = {"type": reel_type, "showReelOnFeed": True, "isAiGenerated": ai_label}
    if collaborators:
        ig["collaborators"] = [{"username": u.lstrip("@"), "deleted": False} for u in collaborators]
    if ig_audio:
        # Instagram 비즈니스 계정(페이스북 페이지 연결)에서만 동작. 검색어 하나로 곡이 정해지지 않으면 후보 목록과 함께 거절됨.
        ig["audioConfiguration"] = {"audioId": ig_audio, "videoVolume": 100, "audioVolume": 25}
        warnings.append("인스타 음원은 비즈니스 계정에서만 붙습니다. 영상에 이미 배경음악이 있다면 겹치지 않게 하세요.")

    info: dict = {
        "autoPublish": mode == "auto",
        "draft": mode == "draft",
        "descendants": [],
        "firstCommentText": first_comment,
        "hasNotReadNotes": False,
        "media": [media_url],
        "mediaAltText": [],
        "providers": [{"network": "instagram"}],
        "publicationDate": {"dateTime": datetime.fromisoformat(at).strftime("%Y-%m-%dT%H:%M:%S"), "timezone": tz},
        "shortener": False,
        "smartLinkData": {"ids": []},
        "text": text,
        "instagramData": ig,
    }
    if cover_url:
        info["videoThumbnailUrl"] = cover_url
    elif manifest.get("cover_ms") is not None:
        info["videoCoverMilliseconds"] = int(manifest["cover_ms"])
    return info, warnings


def make_preview(video: Path, out: Path, max_mb: float = 2.9) -> dict:
    """커넥터 업로드 한도(약 3MB)에 맞춘 720p 미리보기본. 크기를 넘으면 비트레이트를 낮춰 다시 만든다."""
    import hashlib

    from . import ff

    dur = max(1.0, ff.duration_of(video))
    total_kbps = max_mb * 8 * 1000 / dur * 0.92  # 컨테이너 여유분
    v_kbps = max(250, int(total_kbps - 96))
    for _ in range(4):
        ff.run(["-i", str(video), "-vf", "scale=720:-2", "-c:v", "libx264", "-preset", "medium",
                "-b:v", f"{v_kbps}k", "-maxrate", f"{int(v_kbps * 1.2)}k", "-bufsize", f"{v_kbps * 2}k",
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out)])
        size = out.stat().st_size
        if size <= max_mb * 1024 * 1024:
            break
        v_kbps = max(150, int(v_kbps * 0.8))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    return {"path": str(out.resolve()), "mb": round(out.stat().st_size / 1024 / 1024, 2), "sha256": digest,
            "drive_file_ref": f"sha256:{digest}:{out.resolve().as_posix()}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m reels.publish", description="업로드 예약용 값 만들기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("preview", help="커넥터 업로드용 작은 미리보기본 (기본 2.9MB 이하, 720p)")
    pv.add_argument("--manifest", required=True, help="렌더 결과 폴더의 publish.json")
    pv.add_argument("--max-mb", type=float, default=2.9)
    m = sub.add_parser("metricool", help="Metricool createScheduledPost 의 date/info 생성")
    m.add_argument("--manifest", required=True, help="렌더 결과 폴더의 publish.json")
    m.add_argument("--media-url", required=True, help="영상 URL (구글 드라이브 링크 또는 공개 URL)")
    m.add_argument("--at", required=True, help="게시 시각 (현지 시간) 예: 2026-12-01T19:30")
    m.add_argument("--tz", default="Asia/Seoul", help="IANA 시간대 (Metricool getBrandSettings 의 값)")
    m.add_argument("--mode", default="draft", choices=["draft", "notify", "auto"],
                   help="draft=임시저장, notify=예약 시각에 휴대폰 알림 후 직접 게시, auto=자동 게시")
    m.add_argument("--type", default="REEL", choices=["REEL", "TRIAL_REEL"], help="TRIAL_REEL=팔로워 아닌 사람에게 먼저 노출")
    m.add_argument("--ai-label", dest="ai_label", action="store_true", default=None, help="AI 생성 콘텐츠 표시")
    m.add_argument("--no-ai-label", dest="ai_label", action="store_false")
    m.add_argument("--ig-audio", help="인스타 음원 검색어 또는 오디오 ID (비즈니스 계정만)")
    m.add_argument("--first-comment", default="")
    m.add_argument("--cover-url", help="표지 이미지 URL (없으면 영상의 표지 프레임 사용)")
    m.add_argument("--collab", action="append", default=[], help="공동 작성자 인스타 아이디")
    a = ap.parse_args(argv)

    manifest = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
    if a.cmd == "preview":
        video = Path(manifest["video"])
        res = make_preview(video, video.with_name("reel_preview.mp4"), a.max_mb)
        json.dump(res, sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0
    info, warnings = metricool_info(manifest, a.media_url, a.at, a.tz, a.mode, a.type, a.ai_label,
                                    a.ig_audio, a.first_comment, a.cover_url, a.collab)
    out = {"date": _iso_with_offset(a.at, a.tz), "info": json.dumps(info, ensure_ascii=False), "warnings": warnings}
    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
