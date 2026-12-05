"""영상 속 얼굴 가리기 (모자이크 / 블러) — 아이 얼굴 등 개인정보 보호용.

  python -m reels.privacy 입력.mp4 출력.mp4 [--mode mosaic|blur] [--strength 1~10] [--scale 1.8] [--every-frame-fill]

강도(--strength): 1 = 촘촘한 모자이크(윤곽이 어느 정도 보임) … 10 = 큰 덩어리 몇 개. 기본 7.
모자이크는 가리는 범위를 STRENGTH_DIVS 칸으로 나눈다 (얼굴만 보면 그 1/scale 정도).

1) 모든 프레임에서 얼굴을 찾는다 (OpenCV YuNet).
2) 못 찾은 프레임은 가까운 프레임의 위치로 채운다 (--every-frame-fill 이면 영상 전체, 아니면 최대 1.5초 간격까지).
3) 앞뒤 몇 프레임의 위치를 합쳐 빠르게 움직여도 가려지게 한 뒤, 얼굴보다 넉넉한 범위를 가린다.
4) 원본 소리는 그대로 붙인다.
처리 후 반드시 결과 프레임을 눈으로 확인할 것 — 자동 검출은 100% 가 아니다.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np

# 강도 1~10 → 가리는 범위를 가로로 몇 칸으로 나눌지
STRENGTH_DIVS = {1: 26, 2: 22, 3: 18, 4: 15, 5: 12, 6: 10, 7: 7, 8: 5, 9: 4, 10: 3}


def _detect_all(path: Path, min_score: float = 0.6) -> tuple[list[list[tuple[int, int, int, int]]], float, int, int]:
    import cv2

    from .media import _yunet_detector

    det = _yunet_detector()
    if det is None:
        raise RuntimeError("얼굴 검출기(OpenCV YuNet)를 불러오지 못했습니다. opencv-python-headless 설치를 확인하세요.")
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    boxes: list[list[tuple[int, int, int, int]]] = []
    w = h = 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        h, w = fr.shape[:2]
        s = 540 / max(w, h) if max(w, h) > 540 else 1.0
        sm = cv2.resize(fr, (int(w * s), int(h * s))) if s != 1.0 else fr
        det.setInputSize((sm.shape[1], sm.shape[0]))
        _, faces = det.detect(sm)
        cur = []
        if faces is not None:
            for f in faces:
                if float(f[-1]) >= min_score:
                    cur.append(tuple(int(v / s) for v in f[:4]))
        boxes.append(cur)
    cap.release()
    return boxes, fps, w, h


def _fill(boxes, max_gap: int | None):
    """검출이 빈 프레임을 가장 가까운 검출 프레임의 위치로 채운다."""
    idx = [i for i, b in enumerate(boxes) if b]
    if not idx:
        return boxes
    out = []
    for i, b in enumerate(boxes):
        if b:
            out.append(b)
            continue
        j = min(idx, key=lambda k: abs(k - i))
        out.append(boxes[j] if (max_gap is None or abs(j - i) <= max_gap) else [])
    return out


def _regions(boxes, i, window, scale, w, h):
    regs = []
    for k in range(max(0, i - window), min(len(boxes), i + window + 1)):
        for (x, y, bw, bh) in boxes[k]:
            cx, cy = x + bw / 2, y + bh / 2
            side = max(bw, bh) * scale
            x0, y0 = int(max(0, cx - side / 2)), int(max(0, cy - side * 0.55))
            x1, y1 = int(min(w, cx + side / 2)), int(min(h, cy + side * 0.5))
            if x1 > x0 and y1 > y0:
                regs.append((x0, y0, x1, y1))
    return regs


def hide_faces(src: Path, dst: Path, mode: str = "mosaic", scale: float = 1.8, fill_all: bool = False,
               window: int = 3, log=print, strength: int = 7) -> dict:
    import cv2

    strength = max(1, min(10, int(strength)))
    divs = STRENGTH_DIVS[strength]

    boxes, fps, w, h = _detect_all(src)
    found = sum(1 for b in boxes if b)
    boxes = _fill(boxes, None if fill_all else int(fps * 1.5))
    covered = sum(1 for b in boxes if b)
    log(f"얼굴 검출 {found}/{len(boxes)} 프레임 → 가림 처리 {covered}/{len(boxes)} 프레임")

    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
           "-r", f"{fps:.4f}", "-i", "-", "-i", str(src), "-map", "0:v", "-map", "1:a?", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest", str(dst)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cap = cv2.VideoCapture(str(src))
    i = 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        for (x0, y0, x1, y1) in _regions(boxes, i, window, scale, w, h):
            roi = fr[y0:y1, x0:x1]
            if mode == "blur":
                k = max(15, int((x1 - x0) * (0.10 + 0.035 * strength)) | 1)
                fr[y0:y1, x0:x1] = cv2.GaussianBlur(roi, (k, k), 0)
            else:
                block = max(6, (x1 - x0) // divs)
                small = cv2.resize(roi, (max(1, (x1 - x0) // block), max(1, (y1 - y0) // block)),
                                   interpolation=cv2.INTER_AREA)
                fr[y0:y1, x0:x1] = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
        enc.stdin.write(np.ascontiguousarray(fr).tobytes())
        i += 1
    cap.release()
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg 인코딩 실패")
    return {"frames": len(boxes), "detected": found, "covered": covered}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m reels.privacy", description="영상 속 얼굴 모자이크/블러")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--mode", default="mosaic", choices=["mosaic", "blur"])
    ap.add_argument("--strength", type=int, default=7, choices=range(1, 11), metavar="1~10",
                    help="가림 강도: 1 촘촘함(윤곽 일부 보임) … 10 아주 굵음. 기본 7")
    ap.add_argument("--scale", type=float, default=1.8, help="얼굴 크기 대비 가리는 범위 배수")
    ap.add_argument("--every-frame-fill", action="store_true",
                    help="영상 전체에 얼굴이 계속 나올 때: 못 찾은 프레임도 가장 가까운 위치로 모두 가림")
    a = ap.parse_args(argv)
    res = hide_faces(Path(a.src), Path(a.dst), a.mode, a.scale, a.every_frame_fill, strength=a.strength)
    print(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
