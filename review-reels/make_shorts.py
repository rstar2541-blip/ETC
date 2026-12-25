#!/usr/bin/env python3
"""긴 영상 하나 → 쇼츠·릴스 여러 개 (하이라이트 자동 추출).

예)
  # 1) 후보만 보기: candidates.json (구간·점수·대사) → Claude 가 읽고 고르거나 제목(훅)을 붙인다
  python make_shorts.py 라이브.mp4 -o 쇼츠 --list-only

  # 2) 자동으로 상위 5개 만들기 (쉼·군말·다시 말한 부분은 자연스럽게 덜어 냄, 원본 무손실 컷도 저장)
  python make_shorts.py 라이브.mp4 -o 쇼츠 --count 5 --copy-cuts

  # 3) 고른 구간으로 만들기: picks.json = [{"start": 12.3, "end": 41.0, "title": "첫 줄 훅"}, …]
  python make_shorts.py 라이브.mp4 -o 쇼츠 --pick picks.json --aspect both

말하는 영상은 문장 단위로, 노래·공연은 소절 단위로, 말 없는 영상은 장면 단위로 나눕니다.
화면에 자막이 이미 박혀 있으면 자막을 겹쳐 넣지 않고 글자가 잘리지 않게 틀을 잡습니다.

※ 본인이 찍었거나 쓸 권리가 있는 영상에만 쓰세요.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reels.config import Options, ensure_dir
from reels.shorts import ShortOptions, analyze, candidates, render_short, save_candidates


def main() -> int:
    ap = argparse.ArgumentParser(description="긴 영상 → 쇼츠 여러 개")
    ap.add_argument("video", help="긴 영상 파일")
    ap.add_argument("-o", "--out", default="shorts", help="결과 폴더")
    ap.add_argument("--count", type=int, default=5, help="만들 개수 (기본 5)")
    ap.add_argument("--min", dest="min_len", type=float, default=15.0, help="한 편 최소 길이(초)")
    ap.add_argument("--max", dest="max_len", type=float, default=45.0, help="한 편 최대 길이(초)")
    ap.add_argument("--list-only", action="store_true", help="후보(candidates.json)만 만들고 끝")
    ap.add_argument("--pick", help="만들 구간 JSON ([{start, end, title}] 또는 후보 id 목록 [3, 1, 7])")
    ap.add_argument("--cut-silence", type=float, default=0.0, metavar="초",
                    help="쉼을 이 길이보다 길게 두지 않음 (예: 0.3). 안 주면 --pace 에 맞춰 자연스럽게")
    ap.add_argument("--pace", default="natural", choices=["calm", "natural", "fast", "none"],
                    help="말 사이 쉼: calm 여유 · natural 자연스럽게(기본) · fast 빠르게 · none 원본 그대로")
    ap.add_argument("--keep-fillers", action="store_true", help="'음…' 같은 군말과 다시 말한 부분도 남기기")
    ap.add_argument("--no-title", action="store_true", help="제목을 자동으로 고르지 않기")
    ap.add_argument("--bgm", help="배경음악 파일 (말할 때 자동으로 작아짐)")
    ap.add_argument("--words", default="", metavar="이름들", help='영상에 나오는 이름·상품명 (예: "김하나, 진주상회"). 자막을 이 표기로 맞춤')
    ap.add_argument("--turn", default="", metavar="각도", help="옆으로 누운 영상 세우기: 시계 방향으로 돌릴 각도 (90 · 180 · 270)")
    ap.add_argument("--copy-cuts", action="store_true", help="원본 화질 그대로의 무손실 컷(-c copy)도 raw/ 에 저장")
    ap.add_argument("--aspect", default="9:16", choices=["9:16", "16:9", "both"])
    ap.add_argument("--frame", default="auto", choices=["auto", "fill", "fit"],
                    help="auto = 잘리면 안 되는 것이 있으면 넓게 / fill = 얼굴 따라 꽉 채워 자르기 / fit = 블러 배경 위에 전체")
    ap.add_argument("--subs", default="highlight", choices=["highlight", "plain", "off"])
    ap.add_argument("--look", default="none", choices=["none", "natural", "warm", "cool", "vivid", "film", "mono"])
    ap.add_argument("--lut", help="색보정 LUT(.cube)")
    ap.add_argument("--watermark", default="", help="모든 화면에 넣을 글자 (@아이디)")
    ap.add_argument("--denoise", default="auto", choices=["auto", "on", "off"], help="원본 소리 잡음 제거")
    ap.add_argument("--draft", action="store_true", help="절반 크기 빠른 미리보기")
    a = ap.parse_args()

    src = Path(a.video).resolve()
    if not src.exists():
        print(f"파일 없음: {src}", file=sys.stderr)
        return 1
    out = ensure_dir(Path(a.out).resolve())
    wm = a.watermark
    canv = Options.from_dict({"aspect": a.aspect, "quality": "draft" if a.draft else "final"}).canvases()
    opt = ShortOptions(count=a.count, min_len=a.min_len, max_len=max(a.min_len + 1, a.max_len),
                       cut_silence=a.cut_silence, copy_cuts=a.copy_cuts, subtitle_style=a.subs, frame=a.frame,
                       look=a.look, lut=a.lut, watermark=wm, denoise=a.denoise,
                       quality="draft" if a.draft else "final", canvases=canv, pace=a.pace, fillers=not a.keep_fillers,
                       titles=not a.no_title, bgm=a.bgm, names=Options(words=a.words).terms())
    log = lambda m: print(m, flush=True)  # noqa: E731

    given = Options(turn=a.turn, words=a.words)
    an = analyze(src, out / "_work", log, turn=given.turns(1).get(0, 0), denoise=a.denoise, fillers=not a.keep_fillers, names=given.terms())
    cands = candidates(an, opt)
    save_candidates(out / "candidates.json", src, an, cands)
    log(f"후보 {len(cands)}개 → {out / 'candidates.json'}")
    for c in cands[: max(a.count, 8)]:
        log(f"  #{c['id']:2d} {c['start']:7.1f}~{c['end']:7.1f}초 ({c['duration']:.0f}초 → {c['edited']:.0f}초) 점수 {c['score']:.2f}"
            + (f"  “{c['first_line'][:40]}”" if c["first_line"] else ""))
    if a.list_only:
        return 0

    if a.pick:
        raw = json.loads(Path(a.pick).read_text(encoding="utf-8"))
        by_id = {c["id"]: c for c in cands}
        picks = [dict(by_id[p]) if isinstance(p, int) else p for p in raw if not isinstance(p, int) or p in by_id]
    else:
        picks = cands[: a.count]
    picks.sort(key=lambda p: float(p["start"]))
    if not picks:
        print("만들 구간이 없습니다.", file=sys.stderr)
        return 1

    done = []
    for k, p in enumerate(picks, 1):
        done.append(render_short(src, an, p, k, out, opt, log))
    (out / "shorts.json").write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n✅ 쇼츠 {len(done)}개 → {out}")
    for d in done:
        files = ", ".join(Path(v["video"]).name for v in d["outputs"].values())
        print(f"   {d['id']}. {d['start']:.1f}~{d['end']:.1f}초 → {d['duration']:.1f}초  {files}"
              + (f"  [{d['title']}]" if d["title"] else "") + f"  {d['qc']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
