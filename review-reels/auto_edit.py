#!/usr/bin/env python3
"""소재만 넣으면 알아서 편집합니다.

  python auto_edit.py 폴더/                       # 소재를 보고 방식을 정해 바로 만들기
  python auto_edit.py a.mp4 b.mp4 -o 결과 --bgm 음악.mp3 --length 30

방식 (--mode, 기본 auto)
  review   상품 정보나 대본이 있을 때: 대본 + AI 음성 리뷰
  talk     말하는 영상: 긴 쉼·군말·다시 말한 부분을 덜고 자막을 넣음. 말 없는 소재는 설명 화면으로
  montage  말 없는 영상·사진: 음악이 있으면 박자에, 노래·공연이면 소절에, 아니면 현장음에 맞춤
  shorts   긴 영상 하나에서 좋은 대목 여러 개

고쳐서 다시 만들기
  python auto_edit.py 폴더/ --plan-only -o 결과    # 결과/edit.json (문장·컷 목록) 만 만들기
  (edit.json 에서 문장을 지우거나 순서를 바꾸거나 오타를 고친 뒤)
  python auto_edit.py 폴더/ --edit 결과/edit.json -o 결과
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reels import Options, ReviewInfo
from reels.config import IMAGE_EXTS, MODES, VIDEO_EXTS
from reels.edit import load
from reels.folder import read_folder
from reels.studio import Studio


def show_plan(st: Studio, log) -> None:
    d = st.draft
    if d.get("title"):
        log(f"\n제목: {d['title']}")
    for r in d.get("sentences", []):
        cut = f"  (뺀 말: {', '.join(r['cut'])})" if r.get("cut") else ""
        log(f"  {'○' if r['keep'] else '✕'} {r['id']:3d}. [{r['time']}] {r['text']}{cut}" + (f"  ← {r['why']}" if r.get("why") else ""))
    for b in d.get("broll", []):
        log(f"  설명 화면: {b['clip']} {b['from']}초부터 {b['length']}초 → {b['over']}번 문장 위")
    for i, r in enumerate(d.get("shots", []), 1):
        log(f"  {i:3d}. {r['clip']}" + (f" {r['from']}초부터" if "from" in r else "") + (f" {r['length']}초" if "length" in r else "")
            + f"  ({r['why']})" + (f"  “{r['tell']}”" if r.get("tell") else ""))
    for i, r in enumerate(d.get("picks", []), 1):
        log(f"  {'○' if r['use'] else '·'} {i:2d}. {r['start']}~{r['end']}초 → {r['seconds']:.0f}초  {r['title'] or r['text'][:30]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="소재만 넣으면 알아서 편집", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("media", nargs="+", help="사진·영상 파일들 또는 폴더 하나 (폴더에 info.txt·대본.txt·bgm.mp3 가 있으면 함께 씀)")
    ap.add_argument("-o", "--out", help="결과 폴더 (기본: output/<이름>)")
    ap.add_argument("--mode", choices=list(MODES), help="편집 방식 (기본 auto)")
    ap.add_argument("--title", help="화면 위 제목 (안 주면 알아서, '-' 는 제목 없음)")
    ap.add_argument("--length", type=float, metavar="초", help="목표 길이. 말하는 영상은 중요한 말만 남기고, 몽타주는 그 길이로 만듦")
    ap.add_argument("--pace", choices=["calm", "natural", "fast", "none"], help="말 사이 쉼: 여유 · 자연스럽게(기본) · 빠르게 · 그대로")
    ap.add_argument("--keep-fillers", action="store_true", help="'음…' 같은 군말과 다시 말한 부분도 남기기")
    ap.add_argument("--bgm", help="배경음악 파일 (몽타주는 박자에 컷을 맞춤)")
    ap.add_argument("--bgm-volume", type=float)
    ap.add_argument("--style", choices=["auto", "beat", "live", "natural"], help="몽타주: 박자 · 노래/공연 소리 · 현장음")
    ap.add_argument("--mute", action="store_true", help="몽타주에서 현장 소리를 쓰지 않기")
    ap.add_argument("--voice", help="내레이션(edit.json 의 tell) 목소리: female(기본) · male · male2 또는 ko-KR-… 이름")
    ap.add_argument("--rate", type=int, metavar="%%", help="내레이션 빠르기 (기본 10, 차분하게 0)")
    ap.add_argument("--voice-dir", help="내레이션을 직접 녹음했을 때: 문장마다 01.mp3, 02.mp3 … 이 든 폴더")
    ap.add_argument("--wan", choices=["auto", "off"], help="사진 컷을 Wan 2.2 로 입체로 움직이기 (설치돼 있을 때. 기본 auto)")
    ap.add_argument("--prints", choices=["auto", "off"], help="앨범을 찍은 사진은 반듯하게 펴고 네컷 사진은 칸마다 나누기 (기본 auto, 리뷰 제외)")
    ap.add_argument("--turn", metavar="각도", help="옆으로 누운 영상·사진 세우기: 90 (전부) 또는 1:90,3:270 (준 파일 번호:시계 방향 각도)")
    ap.add_argument("--count", type=int, help="쇼츠 개수 (기본 5)")
    ap.add_argument("--aspect", choices=["9:16", "16:9", "both"], help="화면비 (기본 세로)")
    ap.add_argument("--frame", choices=["auto", "fill", "fit"])
    ap.add_argument("--subs", choices=["highlight", "plain", "off"])
    ap.add_argument("--look", choices=["none", "natural", "warm", "cool", "vivid", "film", "mono"])
    ap.add_argument("--lut", help="색보정 LUT(.cube)")
    ap.add_argument("--watermark", help="글자(@아이디) 또는 PNG")
    ap.add_argument("--outro", nargs="?", const="on", choices=["off", "on", "remotion"], help="엔딩 카드")
    ap.add_argument("--words", metavar="이름들", help='영상에 나오는 이름·상품명 (예: "김하나, 진주상회"). 받아쓰기와 자막을 이 표기로 맞춤')
    ap.add_argument("--name", help="상품 이름 (주면 리뷰 방식으로)")
    ap.add_argument("--info-json", help="리뷰 정보 JSON (주면 리뷰 방식으로)")
    ap.add_argument("--script-mode", choices=["auto", "claude", "template"])
    ap.add_argument("--draft", action="store_true", help="절반 크기로 빠르게 미리보기")
    ap.add_argument("--plan-only", action="store_true", help="편집 계획표(edit.json)와 구도 미리보기 그림(plan_1.jpg …)만 만들고 멈추기")
    ap.add_argument("--edit", help="고친 edit.json 으로 만들기")
    a = ap.parse_args()
    log = lambda m: print(m, flush=True)  # noqa: E731

    paths = [Path(p) for p in a.media]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        print("파일 없음: " + ", ".join(missing), file=sys.stderr)
        return 1
    extra: dict = {}
    edits = Path(a.edit) if a.edit else None
    if len(paths) == 1 and paths[0].is_dir():
        fp = read_folder(paths[0])
        for w in fp.warnings:
            log(f"⚠ {w}")
        files, opts, name = fp.media, fp.all_options(), fp.folder.resolve().name
        extra = fp.review()
        edits = edits or fp.edits
    else:
        files, opts, name = [p for p in paths if p.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS], {}, ""
    if not files:
        print("쓸 수 있는 사진·영상이 없습니다.", file=sys.stderr)
        return 1
    if a.name or a.info_json:
        base = json.loads(Path(a.info_json).read_text(encoding="utf-8")) if a.info_json else {}
        extra.update(info=ReviewInfo.from_dict({**base, **({"name": a.name} if a.name else {})}), reviewed=True)
    given = {"mode": a.mode, "title": a.title, "fit_seconds": a.length, "pace": a.pace, "bgm": a.bgm, "bgm_volume": a.bgm_volume, "style": a.style,
             "turn": a.turn, "count": a.count, "aspect": a.aspect, "frame_mode": a.frame, "subtitle_style": a.subs, "look": a.look, "lut": a.lut,
             "watermark": a.watermark, "outro": a.outro, "script_mode": a.script_mode, "words": a.words, "wan": a.wan, "prints": a.prints,
             "voice": a.voice, "rate": a.rate, "voice_dir": a.voice_dir}
    opts.update({k: v for k, v in given.items() if v is not None})
    if a.keep_fillers:
        opts["fillers"] = False
    if a.mute:
        opts["sound"] = "off"
    if a.draft:
        opts["quality"] = "draft"
    out = Path(a.out) if a.out else Path("output") / (name or files[0].stem)
    st = Studio(out, files, Options.from_dict(opts), name=name, edits=load(edits) if edits else None, log=log, **extra)
    if a.plan_only:
        st.plan()
        show_plan(st, log)
        boards = st.preview()
        if boards:
            log(f"\n구도 미리보기: {boards[0]}" + (f" ~ {boards[-1].name}" if len(boards) > 1 else "") + "  (노란 띠 = 자막 자리, 하늘색 띠 = 제목 자리)")
        what = out / ("script.json" if st.mode == "review" else "edit.json")
        log(f"\n편집 계획: {what}  → 고친 뒤 " + ("make_reel.py --from-json 으로" if st.mode == "review" else f"--edit {what} 로") + " 만드세요.")
        return 0
    res = st.render()
    log("\n✅ 완료")
    if res.get("shorts"):
        for d in res["shorts"]:
            log(f"   {d['id']}. {Path(next(iter(d['outputs'].values()))['video']).name}  {d['duration']:.1f}초  {d['title']}  {d['qc']}")
    for layout, o in res["outputs"].items() if not res.get("shorts") else []:
        log(f"   영상 {layout}: {o['video']}  (표지 {o['cover'].name})")
    log(f"   게시글: {res['caption']}\n   한눈에 보기: {res['contact']}\n   편집 리포트: {res['report']}")
    if res.get("edit"):
        log(f"   고치려면: {res['edit']} 를 고친 뒤 --edit 로 다시 실행")
    return 0


if __name__ == "__main__":
    sys.exit(main())
