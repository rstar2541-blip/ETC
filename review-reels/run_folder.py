#!/usr/bin/env python3
"""폴더 단위로 릴스 만들기 (GitHub Actions 가 reels-inbox/<이름>/ 마다 실행).

  python review-reels/run_folder.py reels-inbox/치즈돈까스 -o out/치즈돈까스
  python review-reels/run_folder.py --list folders.txt --out-root out     # 여러 폴더

각 결과 폴더에 reel.mp4 · cover.jpg · reel.srt · caption.txt · publish.json · release.md 가 생깁니다.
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

from reels import Options, Project, ReviewInfo  # noqa: E402
from reels.folder import read_folder  # noqa: E402
from reels.script import Script  # noqa: E402


def render_folder(folder: Path, out: Path, log=print) -> dict:
    fp = read_folder(folder)
    for w in fp.warnings:
        log(f"⚠ {w}")
    if not fp.media:
        raise ValueError(f"{folder}: 사진·영상이 없습니다.")
    opts = dict(fp.options)
    if fp.bgm:
        opts["bgm"] = str(fp.bgm.resolve())
    if fp.voice_dir:
        opts["voice_dir"] = str(fp.voice_dir.resolve())
    if not os.environ.get("ANTHROPIC_API_KEY") and opts.get("script_mode", "auto") == "auto":
        opts["script_mode"] = "template"  # 키가 없으면 바로 템플릿 (불필요한 실패 로그 방지)
    info = ReviewInfo.from_dict(fp.info)
    option = Options.from_dict(opts)

    log(f"▶ {folder.name}: 사진·영상 {len(fp.media)}개 · 상품명 '{info.name}'")
    proj = Project(out, fp.media, info, option, log=log)
    proj.analyze()
    if fp.script_json:
        script = Script.from_dict(json.loads(fp.script_json.read_text(encoding="utf-8")), len(proj.media))
        script.source = "script.json"
    else:
        manual = fp.script_txt.read_text(encoding="utf-8-sig") if fp.script_txt else None
        script = proj.make_script(manual)
    res = proj.render(script)

    no_voice = "none" in res["tts_engines"]
    lines = [
        f"## 🎬 {script.title}",
        "",
        f"- 원본 폴더: `{folder.as_posix()}`",
        f"- 길이: {res['duration']:.1f}초 · 1080×1920 · 대본: {script.source} · 음성: {', '.join(res['tts_engines'])}",
    ]
    if no_voice:
        lines.append("- ⚠ 일부 장면은 AI 음성을 만들지 못해 무음입니다 (자막만).")
    lines += [
        "",
        "**받는 법**: 아래 Assets 에서 `reel.mp4` (영상), `cover.jpg` (표지), `caption.txt` (게시글 문구)를 받으세요.",
        "",
        "### 게시글 문구",
        "```",
        res["caption"].read_text(encoding="utf-8").strip(),
        "```",
        "",
        "### 장면",
    ]
    for i, sc in enumerate(script.scenes, 1):
        em = f" **[{sc.emphasis}]**" if sc.emphasis else ""
        lines.append(f"{i}. {sc.narration}{em}")
    (out / "release.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"folder": str(folder), "out": str(out), "title": script.title, "duration": res["duration"],
            "no_voice": no_voice}


def main() -> int:
    ap = argparse.ArgumentParser(description="폴더 단위 릴스 만들기")
    ap.add_argument("folder", nargs="?", help="사진·영상과 info.txt 가 있는 폴더")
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
            print(f"::error title=릴스 만들기 실패::{folder}: {e}", flush=True)

    Path(a.out_root).mkdir(parents=True, exist_ok=True)
    (Path(a.out_root) / "results.json").write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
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
