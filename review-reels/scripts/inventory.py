#!/usr/bin/env python3
"""리뷰 릴스: 업로드한 사진·영상 목록 만들기.

사용법:
    python3 review-reels/scripts/inventory.py review-reels/projects/<프로젝트>

하는 일:
  1. <프로젝트>/input/ 안의 사진·영상을 모두 찾는다.
  2. 사진은 EXIF 회전을 바로잡고 위치정보(GPS)를 지운 JPEG로 work/norm/ 에 복사한다.
     (HEIC는 pillow-heif가 있으면 변환한다.)
  3. 사진은 미리보기, 영상은 6프레임 콘택트시트를 work/thumbs/ 에 만든다.
     → Claude가 이 이미지를 직접 보고 내용·얼굴·개인정보를 확인한다.
  4. work/inventory.json 과 화면용 표(마크다운)를 출력한다.
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# 윈도우 콘솔·파이프 기본 인코딩(cp949)은 ⚠ 같은 기호를 못 찍으므로 UTF-8로 맞춘다.
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp"}

try:
    from PIL import ExifTags, Image, ImageOps
except ImportError:  # pragma: no cover
    sys.exit("Pillow가 필요합니다: pip install pillow")

try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_OK = True
except ImportError:
    HEIF_OK = False


def orientation(w, h):
    if not w or not h:
        return "?"
    r = w / h
    if r < 0.9:
        return "세로"
    if r > 1.1:
        return "가로"
    return "정사각"


def fmt_dur(sec):
    if sec is None:
        return "-"
    return f"{sec:.1f}초"


def probe_video(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if out.returncode != 0:
        return None
    data = json.loads(out.stdout)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if v is None:
        return None
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(data.get("format", {}).get("duration") or v.get("duration") or 0) or None
    fps = None
    if v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        n, d = v["avg_frame_rate"].split("/")
        fps = round(float(n) / float(d), 2) if float(d) else None
    tags = data.get("format", {}).get("tags", {}) or {}
    taken = tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate")
    has_gps = any(k for k in tags if "location" in k.lower() or "gps" in k.lower())
    return {
        "width": w, "height": h, "duration": dur, "fps": fps,
        "has_audio": a is not None, "taken": taken, "has_gps": has_gps,
    }


def video_contact_sheet(path, dur, dest):
    """영상 길이를 6등분한 지점의 프레임을 3x2 격자로 붙인다."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 6
    dur = dur or 1.0
    step = dur / n
    # fps 필터로 대략 6장을 뽑고 tile로 한 장에 붙인다.
    vf = f"fps=1/{max(step, 0.05):.3f},scale=360:-2,tile=3x2:padding=6:color=white"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", f"{step / 2:.3f}", "-i", str(path),
         "-vf", vf, "-frames:v", "1", str(dest)],
        check=False,
    )
    return dest.exists()


def normalize_photo(path, dest):
    """EXIF 회전을 적용하고 메타데이터(GPS 포함)를 뺀 JPEG로 저장한다."""
    with Image.open(path) as im:
        exif = im.getexif()
        has_gps = bool(exif.get_ifd(0x8825)) if exif else False
        taken = None
        if exif:
            sub = exif.get_ifd(0x8769)
            taken = sub.get(36867) or exif.get(306)
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        dest.parent.mkdir(parents=True, exist_ok=True)
        im.save(dest, "JPEG", quality=92)  # exif 인자를 넘기지 않으므로 메타데이터가 빠진다
        return {"width": im.width, "height": im.height, "has_gps": has_gps, "taken": taken}


def photo_thumb(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im.thumbnail((768, 768))
        im.save(dest, "JPEG", quality=85)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    proj = Path(sys.argv[1]).resolve()
    inp = proj / "input"
    work = proj / "work"
    if not inp.is_dir():
        sys.exit(f"input 폴더가 없습니다: {inp}")

    files = sorted(p for p in inp.rglob("*") if p.is_file() and not p.name.startswith("."))
    items, warnings = [], []
    for i, p in enumerate(files, 1):
        ext = p.suffix.lower()
        rel = p.relative_to(proj).as_posix()
        item = {"no": i, "file": rel, "name": p.name}
        if ext in PHOTO_EXT:
            item["type"] = "사진"
            if ext in {".heic", ".heif"} and not HEIF_OK:
                item["error"] = "HEIC 변환 불가 (pip install pillow-heif 필요)"
                warnings.append(f"{p.name}: HEIC를 읽으려면 pillow-heif가 필요합니다.")
                items.append(item)
                continue
            norm = work / "norm" / (p.stem + ".jpg")
            try:
                meta = normalize_photo(p, norm)
            except Exception as e:  # noqa: BLE001
                item["error"] = f"읽기 실패: {e}"
                warnings.append(f"{p.name}: 사진을 읽지 못했습니다 ({e}).")
                items.append(item)
                continue
            thumb = work / "thumbs" / f"{i:02d}_{p.stem}.jpg"
            photo_thumb(norm, thumb)
            item.update(meta)
            item["normalized"] = norm.relative_to(proj).as_posix()
            item["thumb"] = thumb.relative_to(proj).as_posix()
            item["duration"] = None
            item["has_audio"] = False
        elif ext in VIDEO_EXT:
            item["type"] = "영상"
            meta = probe_video(p)
            if meta is None:
                item["error"] = "ffprobe로 읽지 못함"
                warnings.append(f"{p.name}: 영상을 읽지 못했습니다.")
                items.append(item)
                continue
            item.update(meta)
            thumb = work / "thumbs" / f"{i:02d}_{p.stem}_sheet.jpg"
            if video_contact_sheet(p, meta["duration"], thumb):
                item["thumb"] = thumb.relative_to(proj).as_posix()
        else:
            item["type"] = "기타"
            item["error"] = "사진·영상이 아님 (무시)"
            items.append(item)
            continue

        item["orientation"] = orientation(item.get("width"), item.get("height"))
        if item["orientation"] != "세로":
            warnings.append(f"{p.name}: {item['orientation']} 화면 → 9:16에서는 흐린 배경을 깔고 원본 비율 그대로 넣습니다(잘리지 않게).")
        if min(item.get("width") or 0, item.get("height") or 0) < 720:
            warnings.append(f"{p.name}: 해상도가 낮습니다({item['width']}x{item['height']}). 화질 저하가 보일 수 있습니다.")
        if item["type"] == "영상" and (item.get("duration") or 0) < 1.5:
            warnings.append(f"{p.name}: 1.5초보다 짧은 영상입니다.")
        if item.get("has_gps"):
            warnings.append(f"{p.name}: 위치정보(GPS)가 들어 있습니다. 사진은 작업 사본에서 지웠습니다. 원본 파일을 그대로 올리지 마세요.")
        items.append(item)

    work.mkdir(parents=True, exist_ok=True)
    report = {
        "project": proj.name,
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "items": items,
        "warnings": warnings,
        "counts": {
            "사진": sum(1 for x in items if x["type"] == "사진"),
            "영상": sum(1 for x in items if x["type"] == "영상"),
            "영상_총길이초": round(sum((x.get("duration") or 0) for x in items if x["type"] == "영상"), 1),
        },
    }
    (work / "inventory.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"## 입력 파일 ({report['counts']['사진']}장 사진 / {report['counts']['영상']}개 영상, 영상 합계 {report['counts']['영상_총길이초']}초)\n")
    print("| # | 파일 | 종류 | 해상도 | 방향 | 길이 | 소리 | 위치정보 | 미리보기 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for x in items:
        if "error" in x:
            print(f"| {x['no']} | {x['name']} | {x['type']} | - | - | - | - | - | ⚠ {x['error']} |")
            continue
        print(
            f"| {x['no']} | {x['name']} | {x['type']} | {x['width']}x{x['height']} | {x['orientation']} | "
            f"{fmt_dur(x.get('duration'))} | {'있음' if x.get('has_audio') else '-'} | "
            f"{'있음' if x.get('has_gps') else '-'} | {x.get('thumb', '-')} |"
        )
    if warnings:
        print("\n### 확인할 점")
        for w in warnings:
            print(f"- {w}")
    print(f"\n저장: {work / 'inventory.json'}")


if __name__ == "__main__":
    main()
