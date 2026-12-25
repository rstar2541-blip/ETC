#!/usr/bin/env python3
"""폴더 단위로 영상 만들기 (GitHub Actions 가 reels-inbox/<이름>/ 마다 실행).

  python review-reels/run_folder.py reels-inbox/치즈돈까스 -o out/치즈돈까스
  python review-reels/run_folder.py --list folders.txt --out-root out     # 여러 폴더

폴더에 상품 정보(info.txt)나 대본이 있으면 리뷰로, 없으면 소재를 보고 알아서 편집합니다 (말하는 영상 컷편집 · 몽타주 · 쇼츠).
전에 만든 edit.json 을 고쳐서 폴더에 넣으면 그대로 다시 만듭니다.

결과 폴더: reel.mp4(쇼츠는 short_01.mp4 …) · cover.jpg · reel.srt · caption.txt · publish.json · report.md · release.md · assets.txt
GITHUB_STEP_SUMMARY 가 있으면 실행 요약 화면에 결과를 적습니다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reels import Options  # noqa: E402
from reels.config import MODES  # noqa: E402
from reels.edit import load  # noqa: E402
from reels.folder import read_folder  # noqa: E402
from reels.studio import Studio  # noqa: E402


def contents(st: Studio, res: dict) -> list[str]:
    """영상에 들어간 내용 (장면별 대사 · 남긴 문장 · 컷 · 쇼츠 목록)."""
    if res["mode"] == "review":
        return ["### 장면"] + [f"{i}. {sc.narration}" + (f" **[{sc.emphasis}]**" if sc.emphasis else "")
                             for i, sc in enumerate(st.script_data.scenes, 1)]
    if res["mode"] == "shorts":
        return ["### 쇼츠"] + [f"{d['id']}. `{Path(d['video']).name}` · {d['duration']:.0f}초 · {d['title'] or '제목 없음'} · {d['qc']}"
                             for d in res["shorts"]]
    d = st.draft
    if res["mode"] == "talk":
        kept, gone = [r for r in d["sentences"] if r["keep"]], [r for r in d["sentences"] if not r["keep"]]
        out = ["### 남긴 말"] + [f"{i}. {r['text']}" for i, r in enumerate(kept, 1)]
        return out + (["", "### 뺀 말"] + [f"- {r['text']} — {r.get('why', '')}" for r in gone] if gone else [])
    return ["### 컷"] + [f"{i}. `{r['clip']}`" + (f" {r['from']}초부터" if "from" in r else "") + f" {r['length']}초 — {r['why']}"
                        for i, r in enumerate(d["shots"], 1)]


def render_folder(folder: Path, out: Path, log=print) -> dict:
    fp = read_folder(folder)
    for w in fp.warnings:
        log(f"⚠ {w}")
    if not fp.media:
        raise ValueError(f"{folder}: 사진·영상이 없습니다.")
    log(f"▶ {folder.name}: 사진·영상 {len(fp.media)}개" + (f" · 상품명 '{fp.info.get('name', '')}'" if fp.reviewed else ""))
    st = Studio(out, fp.media, Options.from_dict(fp.all_options()), name=folder.resolve().name,
                edits=load(fp.edits) if fp.edits else None, log=log, **fp.review())
    res = st.render()

    first, title = next(iter(res["outputs"].values())), res["title"] or folder.name
    shorts = res.get("shorts")
    facts = [f"{sum(d['duration'] for d in shorts):.0f}초 ({len(shorts)}편)" if shorts else f"{res['duration']:.1f}초",
             f"{first['width']}×{first['height']}" + (" + 16:9" if len(res["outputs"]) > 1 else ""), MODES[res["mode"]]]
    if res["mode"] == "review":
        facts += [f"대본: {st.script_data.source}", f"음성: {', '.join(res['tts_engines']) or '없음'}"]
    no_voice = "none" in res["tts_engines"]
    lines = [f"## 🎬 {title}", "", f"- 원본 폴더: `{folder.as_posix()}`", f"- {' · '.join(facts)}", f"- 자동 검수: {res['qc']['summary']}"]
    if no_voice:
        lines.append("- ⚠ 일부 장면은 AI 음성을 만들지 못해 무음입니다 (자막만).")
    if st.opt.quality == "draft":
        lines.append("- ⚠ 초안(절반 크기)입니다. info.txt 의 품질을 '최종' 으로 바꾸고 다시 만들어 올리세요.")
    lines += ["", "**받는 법**: 아래 Assets 에서 영상(mp4), 표지, 게시글 문구(`caption.txt`)를 받으세요."]
    if res.get("edit"):
        lines.append("**고치는 법**: `edit.json` 에서 문장·컷을 지우거나 순서를 바꾼 뒤 원본 폴더에 넣고 커밋하면 그대로 다시 만듭니다.")
    lines += ["", "### 게시글 문구", "```", res["caption"].read_text(encoding="utf-8").strip(), "```", "", *contents(st, res)]
    (st.work / "release.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Releases 에 올릴 파일: "경로#이름표" 한 줄씩
    (st.work / "assets.txt").write_text("".join(f"{p}#{label.replace('#', ' ')}\n" for p, label in res["files"]), encoding="utf-8")
    return {"folder": str(folder), "out": str(out), "title": title, "mode": res["mode"], "duration": res["duration"],
            "no_voice": no_voice, "qc": res["qc"]["summary"]}


def main() -> int:
    ap = argparse.ArgumentParser(description="폴더 단위로 영상 만들기")
    ap.add_argument("folder", nargs="?", help="사진·영상이 있는 폴더 (info.txt · 대본.txt · bgm.mp3 · edit.json 은 있으면 씀)")
    ap.add_argument("-o", "--out", help="결과 폴더 (folder 하나일 때)")
    ap.add_argument("--list", help="폴더 경로를 한 줄씩 적은 파일")
    ap.add_argument("--out-root", default="out", help="--list 일 때 결과가 모일 폴더")
    a = ap.parse_args()

    jobs: list[tuple[Path, Path]] = []
    if a.list:
        for line in Path(a.list).read_text(encoding="utf-8").splitlines():
            if line.strip():
                f = Path(line.strip())
                jobs.append((f, Path(a.out_root) / f.name))
    elif a.folder:
        f = Path(a.folder)
        jobs.append((f, Path(a.out or Path(a.out_root) / f.name)))
    else:
        ap.error("folder 또는 --list 를 주세요.")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    done, failed = [], []
    for folder, out in jobs:
        try:
            done.append(render_folder(folder, out, log=lambda m: print(m, flush=True)))
        except Exception as e:
            traceback.print_exc()
            failed.append((folder, str(e)))
            print(f"::error title=영상 만들기 실패::{folder}: {e}", flush=True)

    if a.list or not a.out:                                # 여러 개를 만들 때만 전체 목록을 남긴다
        root = Path(a.out_root)
        root.mkdir(parents=True, exist_ok=True)
        (root / "results.json").write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as s:
            for d in done:
                s.write(Path(d["out"], "release.md").read_text(encoding="utf-8") + "\n")
            for folder, err in failed:
                s.write(f"## ❌ {folder}\n\n```\n{err}\n```\n\n")
    print(f"\n완료 {len(done)}개, 실패 {len(failed)}개")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
