#!/usr/bin/env python3
"""긴 영상 하나 → 쇼츠·릴스 여러 개 (하이라이트 자동 추출).

예)
  # 1) 후보만 보기: candidates.json (구간·점수·대사) → Claude 가 읽고 고르거나 제목(훅)을 붙인다
  python make_shorts.py 라이브.mp4 -o 쇼츠 --list-only

  # 2) 자동으로 상위 5개 만들기 (0.3초 넘는 무음은 잘라 점프컷, 원본 무손실 컷도 저장)
  python make_shorts.py 라이브.mp4 -o 쇼츠 --count 5 --cut-silence 0.3 --copy-cuts

  # 3) 고른 구간으로 만들기: picks.json = [{"start": 12.3, "end": 41.0, "title": "첫 줄 훅"}, …]
  python make_shorts.py 라이브.mp4 -o 쇼츠 --pick picks.json --aspect both

※ 본인이 찍었거나 쓸 권리가 있는 영상에만 쓰세요.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reels.config import IMAGE_EXTS, Options, ensure_dir
from reels.shorts import ShortOptions, analyze, candidates, render_short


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
                    help="이 길이보다 긴 무음을 잘라 점프컷 (예: 0.3)")
    ap.add_argument("--copy-cuts", action="store_true", help="원본 화질 그대로의 무손실 컷(-c copy)도 raw/ 에 저장")
    ap.add_argument("--aspect", default="9:16", choices=["9:16", "16:9", "both"])
    ap.add_argument("--frame", default="fill", choices=["fill", "fit"],
                    help="fill = 얼굴 따라 꽉 채워 자르기 / fit = 블러 배경 위에 전체")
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
    if wm and Path(wm).suffix.lower() in IMAGE_EXTS:
        print("⚠ 쇼츠에는 글자 워터마크만 넣을 수 있어 그림 워터마크는 건너뜁니다.")
        wm = ""
    canv = Options.from_dict({"aspect": a.aspect, "quality": "draft" if a.draft else "final"}).canvases()
    opt = ShortOptions(count=a.count, min_len=a.min_len, max_len=max(a.min_len + 1, a.max_len),
                       cut_silence=a.cut_silence, copy_cuts=a.copy_cuts, subtitle_style=a.subs, frame=a.frame,
                       look=a.look, lut=a.lut, watermark=wm, denoise=a.denoise,
                       quality="draft" if a.draft else "final", canvases=canv)
    log = lambda m: print(m, flush=True)  # noqa: E731

    an = analyze(src, out / "_analysis", log)
    cands = candidates(an, opt)
    (out / "candidates.json").write_text(json.dumps({
        "source": str(src), "duration": round(an.duration, 2), "transcript": an.transcript_source,
        "candidates": cands}, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"후보 {len(cands)}개 → {out / 'candidates.json'}")
    for c in cands[: max(a.count, 8)]:
        log(f"  #{c['id']:2d} {c['start']:7.1f}~{c['end']:7.1f}초 ({c['duration']:.0f}초) 점수 {c['score']:.2f}"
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
              + (f"  [{d['title']}]" if d["title"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
