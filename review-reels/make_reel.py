#!/usr/bin/env python3
"""명령줄로 리뷰 릴스 만들기.

예)
  python make_reel.py 사진폴더/ --name "치즈 돈까스" --category food --price "12,900원" \
      --rating 4.5 --pros "겉바속촉" --pros "치즈가 쭉 늘어나요" --cons "조금 짜요" \
      --verdict "재방문 의사 있음" -o 결과

  # 대본을 직접 쓰고 싶을 때 (한 줄 = 한 장면, [미디어번호] 대사 | 강조문구)
  python make_reel.py a.jpg b.mp4 --script 대본.txt -o 결과
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reels import Options, Project, ReviewInfo
from reels.config import IMAGE_EXTS, VIDEO_EXTS
from reels.script import Script


def collect(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(x for x in p.iterdir() if x.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS)
        elif p.exists():
            out.append(p)
        else:
            print(f"파일 없음: {p}", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="사진·영상으로 자막 + AI 음성 리뷰 릴스 만들기")
    ap.add_argument("media", nargs="+", help="사진/영상 파일 또는 폴더 (순서대로 사용)")
    ap.add_argument("-o", "--out", default="output", help="결과 폴더")
    g = ap.add_argument_group("리뷰 정보")
    g.add_argument("--name", default="", help="상품/메뉴 이름")
    g.add_argument("--category", default="product", choices=["food", "product", "goods", "etc"])
    g.add_argument("--price", default="")
    g.add_argument("--rating", type=float)
    g.add_argument("--pros", action="append", default=[], help="좋았던 점 (여러 번 사용 가능)")
    g.add_argument("--cons", action="append", default=[], help="아쉬운 점 (여러 번 사용 가능)")
    g.add_argument("--verdict", default="", help="한줄평")
    g.add_argument("--tone", default="friendly", choices=["friendly", "honest", "energetic"])
    g.add_argument("--notes", default="", help="Claude 에게 줄 추가 메모")
    g.add_argument("--sponsored", action="store_true", help="협찬/광고 표기")
    g.add_argument("--seconds", type=int, default=30, help="목표 길이(초)")
    g.add_argument("--info-json", help="리뷰 정보를 JSON 파일로 (구글 시트 한 줄 등) - 위 옵션보다 우선")
    s = ap.add_argument_group("대본")
    s.add_argument("--script", help="직접 쓴 대본 txt (한 줄 = 한 장면)")
    s.add_argument("--from-json", help="편집한 script.json 으로 바로 렌더")
    s.add_argument("--script-mode", default="auto", choices=["auto", "claude", "template"])
    s.add_argument("--script-only", action="store_true", help="대본(script.json)만 만들고 종료")
    v = ap.add_argument_group("영상")
    v.add_argument("--voice", default="female", choices=["female", "male", "male2"])
    v.add_argument("--rate", type=int, default=10, help="말 속도 %% (기본 +10)")
    v.add_argument("--tts", default="auto", choices=["auto", "edge", "gtts", "none"])
    v.add_argument("--voice-dir", help="장면별 음성 파일 폴더 (01.mp3, 02.wav …) - 직접 녹음이나 다른 AI 음성 사용")
    v.add_argument("--frame", default="auto", choices=["auto", "fill", "fit"])
    v.add_argument("--transition", default="mix", choices=["mix", "fade", "slide", "none"])
    v.add_argument("--subs", default="highlight", choices=["highlight", "plain", "off"])
    v.add_argument("--no-title", action="store_true")
    v.add_argument("--original-audio", type=float, default=0.0, help="원본 영상 소리 볼륨 0~1")
    v.add_argument("--bgm", help="배경음악 파일")
    v.add_argument("--bgm-volume", type=float, default=0.18)
    v.add_argument("--fit", type=float, default=0.0, metavar="초",
                   help="영상을 이 길이에 맞춤: 문장 사이 쉼을 줄이고, 목소리를 조금 빠르게(최대 1.35배), 영상은 그만큼 배속")
    v.add_argument("--aspect", default="9:16", choices=["9:16", "16:9", "both"],
                   help="화면 비율. both = 같은 대본으로 릴스(9:16)와 유튜브(16:9)를 함께")
    v.add_argument("--draft", action="store_true", help="절반 크기로 빠르게 미리보기(540p 프록시). 올릴 때는 빼고 다시 렌더")
    v.add_argument("--cover-at", type=float, default=0.0, metavar="초", help="표지로 쓸 시점 (기본 0 = 첫 프레임)")
    v.add_argument("--jcut", type=float, default=0.0, metavar="초",
                   help="J컷: 다음 장면 목소리를 화면 전환보다 먼저 시작 (0.1~0.3 권장)")
    v.add_argument("--align", default="auto", choices=["auto", "whisper", "energy", "off"],
                   help="단어 타이밍이 없는 음성(외부 파일 등)의 자막 맞추기 방식")
    v.add_argument("--voice-clean", default="auto", choices=["auto", "on", "off"],
                   help="외부 음성 정리: 잡음 제거(auto=잡음 있을 때만) → 0.3초 넘는 쉼 줄이기 → 음량 맞추기")
    v.add_argument("--look", default="none",
                   choices=["none", "natural", "warm", "cool", "vivid", "film", "mono"], help="시리즈 색감 프리셋")
    v.add_argument("--lut", help="색보정 LUT 파일(.cube) - --look 보다 우선")
    v.add_argument("--watermark", default="", help="모든 화면에 넣을 글자(@아이디) 또는 PNG 파일")
    v.add_argument("--outro", nargs="?", const="on", default="off", choices=["off", "on", "remotion"],
                   help="모션 그래픽 엔딩 카드 (상품명·별점·가격·저장하고 팔로우). remotion = Remotion 으로 렌더")
    v.add_argument("--outro-seconds", type=float, default=2.2)
    v.add_argument("--stabilize", default="auto", choices=["auto", "off"], help="손떨림 보정 (기본 auto)")
    v.add_argument("--match", default="auto", choices=["auto", "off"], help="다른 컷보다 눈에 띄게 어둡거나 밝은 컷만 살짝 맞춤 (기본 auto)")
    v.add_argument("--wan", default="auto", choices=["auto", "off"], help="사진 컷을 Wan 2.2 로 입체로 움직이기 (설치돼 있을 때. 기본 auto)")
    v.add_argument("--turn", default="", metavar="각도", help="옆으로 누운 영상 세우기: 90 (전부) 또는 1:90,3:270 (소재 번호:시계 방향 각도)")
    v.add_argument("--outro-cta", default="저장하고 팔로우", help="엔딩 카드 버튼 문구")
    args = ap.parse_args()

    files = collect(args.media)
    if not files:
        print("사용할 사진/영상이 없습니다.", file=sys.stderr)
        return 1

    split = lambda xs: [y.strip() for x in xs for y in x.split(";") if y.strip()]  # noqa: E731
    info = ReviewInfo(
        name=args.name, category=args.category, price=args.price, rating=args.rating,
        pros=split(args.pros), cons=split(args.cons), verdict=args.verdict, tone=args.tone,
        notes=args.notes, sponsored=args.sponsored, target_seconds=args.seconds,
    )
    if args.info_json:
        info = ReviewInfo.from_dict(json.loads(Path(args.info_json).read_text(encoding="utf-8")))
    opt = Options.from_dict({
        "voice": args.voice, "rate": args.rate, "tts": args.tts, "frame_mode": args.frame,
        "transition": args.transition, "subtitle_style": args.subs, "show_title": not args.no_title,
        "original_audio": args.original_audio, "bgm": args.bgm, "bgm_volume": args.bgm_volume,
        "script_mode": args.script_mode, "voice_dir": args.voice_dir, "fit_seconds": args.fit,
        "aspect": args.aspect, "quality": "draft" if args.draft else "final", "cover_at": args.cover_at,
        "jcut": args.jcut, "align": args.align, "voice_clean": args.voice_clean, "look": args.look,
        "lut": args.lut, "watermark": args.watermark, "outro": args.outro, "outro_seconds": args.outro_seconds,
        "outro_cta": args.outro_cta, "stabilize": args.stabilize, "match": args.match, "turn": args.turn, "wan": args.wan,
    })

    def progress(frac, msg=""):
        pass

    proj = Project(Path(args.out), files, info, opt, log=lambda m: print(m, flush=True), progress=progress)
    proj.analyze()

    if args.from_json:
        script = Script.from_dict(json.loads(Path(args.from_json).read_text(encoding="utf-8")), len(proj.media))
    else:
        manual = Path(args.script).read_text(encoding="utf-8") if args.script else None
        script = proj.make_script(manual)

    print(f"\n제목: {script.title}  (대본: {script.source})")
    for i, sc in enumerate(script.scenes, 1):
        em = f"  [{sc.emphasis}]" if sc.emphasis else ""
        print(f"  {i:2d}. ({','.join(str(m + 1) for m in sc.media)}) {sc.narration}{em}")
    if args.script_only:
        print(f"\n대본 저장: {Path(args.out) / 'script.json'}  → 수정 후 --from-json 으로 렌더하세요.")
        print(f"장면별 대사: {Path(args.out) / 'narration.json'}  (외부 TTS 로 01.mp3, 02.mp3 … 를 만들어 --voice-dir 로)")
        return 0

    res = proj.render(script)
    print("\n✅ 완료")
    for layout, o in res["outputs"].items():
        print(f"   영상 {layout}: {o['video']}  (표지 {o['cover'].name})")
    print(f"   자막: {res['srt']} · {res['vtt'].name}\n   게시글: {res['caption']}")
    if res.get("caption_youtube"):
        print(f"   유튜브 설명: {res['caption_youtube']}")
    print(f"   업로드 정보: {res['publish']}\n   한눈에 보기: {res['contact']}\n   편집 리포트: {res['report']}  ({res['qc']['summary']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
