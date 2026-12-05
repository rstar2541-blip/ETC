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
    v.add_argument("--voice-dir", help="장면별 음성 파일 폴더 (01.mp3, 02.wav …) - Higgsfield/직접 녹음 음성 사용")
    v.add_argument("--frame", default="auto", choices=["auto", "fill", "fit"])
    v.add_argument("--transition", default="mix", choices=["mix", "fade", "slide", "none"])
    v.add_argument("--subs", default="highlight", choices=["highlight", "plain", "off"])
    v.add_argument("--no-title", action="store_true")
    v.add_argument("--original-audio", type=float, default=0.0, help="원본 영상 소리 볼륨 0~1")
    v.add_argument("--bgm", help="배경음악 파일")
    v.add_argument("--bgm-volume", type=float, default=0.18)
    v.add_argument("--fit", type=float, default=0.0, metavar="초",
                   help="영상을 이 길이에 맞춤: 문장 사이 쉼을 줄이고, 목소리를 조금 빠르게(최대 1.35배), 영상은 그만큼 배속")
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
    print(f"\n✅ 영상: {res['video']}\n   자막: {res['srt']}\n   표지: {res['cover']}\n   게시글: {res['caption']}"
          f"\n   업로드 정보: {res['publish']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
