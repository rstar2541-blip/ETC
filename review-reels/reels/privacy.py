"""영상 속 얼굴 가리기 (모자이크 / 블러) — 아이 얼굴 등 개인정보 보호용.

  python -m reels.privacy 입력.mp4 출력.mp4 [--mode mosaic|blur] [--strength 1~10] [--scale 1.8] [--every-frame-fill]
  python -m reels.privacy 입력.mp4 출력.mp4 --keep 0.4,0.6@2              # 이 얼굴만 남기고 나머지는 모두 가림

강도(--strength): 1 = 촘촘한 모자이크(윤곽이 어느 정도 보임) … 10 = 큰 덩어리 몇 개. 기본 7.
모자이크는 가리는 범위를 STRENGTH_DIVS 칸으로 나눈다 (얼굴만 보면 그 1/scale 정도).

1) 모든 프레임에서 얼굴을 찾는다 (OpenCV YuNet).
2) 못 찾은 프레임은 가까운 프레임의 위치로 채운다 (--every-frame-fill 이면 영상 전체, 아니면 최대 1.5초 간격까지).
   --keep 을 쓸 때는 카메라가 움직인 만큼 그 자리도 함께 옮긴다 (걸으며 찍은 영상에서 엉뚱한 곳이 뭉개지지 않게).
   이때 0.3초도 안 보인 얼굴은 그 앞뒤 1.5초만 가린다.
3) 앞뒤 몇 프레임의 위치를 합쳐 빠르게 움직여도 가려지게 한 뒤, 얼굴보다 넉넉한 범위를 가린다.
4) 원본 소리는 그대로 붙인다.

남길 얼굴(--keep 가로,세로@초): 화면의 어디쯤(0~1)에 몇 초에 있는 얼굴인지 적는다. 여러 번 적을 수 있다.
  우리 아이만 보이고 다른 아이들은 가려야 할 때 쓴다. 적지 않은 얼굴은 모두 가리므로, 빠뜨리면 가려지는 쪽으로 틀린다.
  얼굴마다 이어서 따라가고(잠깐 고개를 돌려도), 남길 얼굴 위에는 옆 사람의 모자이크가 겹치지 않게 한다.
처리 후 반드시 결과 프레임을 눈으로 확인할 것 — 자동 검출은 100% 가 아니다.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# 강도 1~10 → 가리는 범위를 가로로 몇 칸으로 나눌지
STRENGTH_DIVS = {1: 26, 2: 22, 3: 18, 4: 15, 5: 12, 6: 10, 7: 7, 8: 5, 9: 4, 10: 3}
LOOK = 960                 # 얼굴을 찾을 때 보는 크기 (긴 쪽, 화소). 여럿이 멀리 앉은 장면의 작은 얼굴까지 잡으려면 이 정도는 돼야 한다


def _detect_all(path: Path, min_score: float = 0.6) -> tuple[list[list[tuple[int, int, int, int]]], float, int, int]:
    import cv2

    from .vision import yunet_detector

    det = yunet_detector()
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
        s = LOOK / max(w, h) if max(w, h) > LOOK else 1.0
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


# ---------------------------------------------------------------- 사람마다 따라가기 (남길 얼굴을 고를 때)

@dataclass
class Track:
    """한 사람의 얼굴 {프레임: (가운데 x, 가운데 y, 크기)}"""
    at: dict[int, tuple[float, float, float]] = field(default_factory=dict)

    def where(self, i: int, drift=None) -> tuple[float, float, float]:
        """i번 프레임의 자리. 못 찾은 프레임은 앞뒤 자리 사이를 고르게 잇고, 처음 보이기 전과 마지막으로 보인 뒤는 카메라가 움직인 만큼 옮긴다."""
        if i in self.at:
            return self.at[i]
        k = sorted(self.at)
        if drift is not None and not k[0] < i < k[-1]:
            return drift(self.at[k[0] if i < k[0] else k[-1]], k[0] if i < k[0] else k[-1], i)
        return tuple(float(np.interp(i, k, [self.at[j][d] for j in k])) for d in range(3))


def follow(boxes: list[list[tuple[int, int, int, int]]], fps: float) -> list[Track]:
    """프레임마다 찾은 얼굴을 사람별로 잇는다. 고개를 돌려 한참 안 보이다가 같은 자리에서 다시 보이면 같은 사람으로 본다."""
    tracks: list[Track] = []
    for i, found in enumerate(boxes):
        here = [(x + w / 2, y + h / 2, float(max(w, h))) for x, y, w, h in found]
        pairs = []
        for n, t in enumerate(tracks):
            last = max(t.at)
            x, y, s = t.at[last]
            far = 1.0 if i - last <= 1.5 * fps else 0.7
            for k, (a, b, z) in enumerate(here):
                d = float(np.hypot(a - x, b - y)) / max(1.0, min(s, z))
                if d < far and 0.5 < z / max(1.0, s) < 2.0:
                    pairs.append((d + 0.02 * min(50, i - last) / max(1.0, fps), n, k))
        old, new = set(), set()
        for _, n, k in sorted(pairs):
            if n not in old and k not in new:
                tracks[n].at[i] = here[k]
                old.add(n)
                new.add(k)
        tracks += [Track({i: f}) for k, f in enumerate(here) if k not in new]
    return tracks


def points_of(keep) -> list[tuple[float, float, float]]:
    """"0.4,0.6@2" → (가로, 세로, 초)"""
    out = []
    for k in keep or ():
        if isinstance(k, str):
            m = re.fullmatch(r"\s*(0?\.\d+|[01](?:\.\d+)?)\s*,\s*(0?\.\d+|[01](?:\.\d+)?)\s*(?:@\s*(\d+(?:\.\d+)?))?\s*", k)
            if not m or max(float(m[1]), float(m[2])) > 1:
                raise ValueError(f"남길 얼굴 '{k}' 을(를) 읽지 못했습니다. 가로,세로@초 로 적어 주세요 (예: 0.4,0.6@2)")
            k = (float(m[1]), float(m[2]), float(m[3] or 0))
        out.append((float(k[0]), float(k[1]), float(k[2]) if len(k) > 2 else 0.0))
    return out


def kept_tracks(tracks: list[Track], keep: list[tuple[float, float, float]], fps: float, w: int, h: int) -> set[int]:
    """남기라고 적은 자리에 있는 얼굴의 번호. 그 자리에 얼굴이 없으면 엉뚱한 사람을 남기지 않게 멈춘다."""
    out = set()
    for x, y, t in keep:
        i, best = int(round(t * fps)), None
        for n, tr in enumerate(tracks):
            near = min(tr.at, key=lambda j: abs(j - i))
            if abs(near - i) > 1.0 * fps:
                continue
            a, b, s = tr.at[near]
            d = float(np.hypot(a - x * w, b - y * h)) / max(1.0, s)
            if d < 1.2 and (best is None or d < best[0]):
                best = (d, n)
        if best is None:
            raise ValueError(f"{t:g}초의 가로 {x:g}, 세로 {y:g} 자리에서 얼굴을 찾지 못했습니다. 그 얼굴이 정면으로 보이는 순간의 자리를 적어 주세요.")
        out.add(best[1])
    return out


def _mash(roi: np.ndarray, mode: str, block: int) -> np.ndarray:
    """모자이크(block 화소짜리 칸)나 블러로 뭉갠 그림."""
    import cv2

    h, w = roi.shape[:2]
    if mode == "blur":
        k = max(15, block) | 1
        return cv2.GaussianBlur(roi, (k, k), 0)
    small = cv2.resize(roi, (max(1, w // block), max(1, h // block)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def _block_of(width: float, mode: str, strength: int) -> int:
    return int(width * (0.10 + 0.035 * strength)) if mode == "blur" else max(6, int(width) // STRENGTH_DIVS[strength])


def camera_drift(src: Path, w: int, h: int, log=print):
    """카메라가 움직인 길을 재서, a번 프레임의 한 자리가 b번 프레임에서는 어디인지 알려 주는 함수를 만든다. 잴 수 없으면 None."""
    from .ff import video_info
    from .vision import camera_path

    try:
        info = video_info(src)
        P, trust = camera_path(Path(src), info, 0.0, info.duration, info.fps)
    except Exception as e:  # noqa: BLE001 — 못 재면 예전처럼 같은 자리를 가린다
        log(f"카메라 움직임을 재지 못해 같은 자리를 가립니다 ({e})")
        return None
    if len(P) < 2:
        return None
    mid = np.array([w / 2, h / 2])

    def move(spot: tuple[float, float, float], a: int, b: int) -> tuple[float, float, float]:
        p, q = P[min(a, len(P) - 1)], P[min(b, len(P) - 1)]
        k, r = float(np.exp(np.clip(q[3] - p[3], -1.5, 1.5))), q[2] - p[2]
        turn = np.array([[np.cos(r), -np.sin(r)], [np.sin(r), np.cos(r)]])
        x, y = mid + k * turn @ (np.array(spot[:2]) - mid) + (q[:2] - p[:2]) * w
        return float(x), float(y), spot[2] * k

    return move


def hide_others(fr: np.ndarray, i: int, tracks: list[Track], kept: set[int], sizes: list[float], *, window: int, scale: float,
                mode: str, strength: int, count: int, reach: int, fps: float, drift=None) -> np.ndarray:
    """i번 프레임에서 남길 얼굴(kept)만 빼고 모두 둥글게 가린다. sizes = 사람마다 얼굴 크기 (모자이크 칸이 내내 같은 크기이도록)."""
    import cv2

    h, w = fr.shape[:2]
    mask, hid = np.zeros((h, w), np.float32), fr.copy()
    for k, t in enumerate(tracks):
        if k in kept:
            continue
        far = reach if len(t.at) >= 0.3 * fps else min(reach, int(1.5 * fps))      # 잠깐 스친 것은 그 앞뒤만
        a, z = min(t.at) - far, max(t.at) + far
        spots = [t.where(j, drift) for j in range(max(0, i - window), min(count, i + window + 1)) if a <= j <= z]
        if not spots:
            continue
        box = [w, h, 0, 0]
        for x, y, s in spots:
            rx, ry, y = 0.50 * s * scale, 0.60 * s * scale, y - 0.04 * s     # 얼굴은 위아래로 길다
            cv2.ellipse(mask, (int(x), int(y)), (max(3, int(rx)), max(3, int(ry))), 0, 0, 360, 1.0, -1)
            box = [min(box[0], x - rx - 8), min(box[1], y - ry - 8), max(box[2], x + rx + 8), max(box[3], y + ry + 8)]
        q = _block_of(sizes[k] * scale, mode, strength)
        x0, y0 = max(0, int(box[0] // q) * q), max(0, int(box[1] // q) * q)          # 칸을 화면에 붙여 두어 얼굴이 움직여도 지글거리지 않게
        x1, y1 = min(w, int(box[2] // q + 1) * q), min(h, int(box[3] // q + 1) * q)
        if x1 > x0 and y1 > y0:
            hid[y0:y1, x0:x1] = _mash(fr[y0:y1, x0:x1], mode, q)
    for k in kept:
        t = tracks[k]
        if min(abs(j - i) for j in t.at) <= 0.75 * fps:    # 남길 얼굴이 어디 있는지 확실할 때만 그 자리를 비운다
            x, y, s = t.where(i)
            cv2.ellipse(mask, (int(x), int(y)), (max(3, int(0.52 * s)), max(3, int(0.66 * s))), 0, 0, 360, 0.0, -1)
    m = cv2.GaussianBlur(mask, (0, 0), 1.6)[..., None]
    return (hid * m + fr * (1 - m)).astype(np.uint8)


def hide_faces(src: Path, dst: Path, mode: str = "mosaic", scale: float = 1.8, fill_all: bool = False,
               window: int = 3, log=print, strength: int = 7, keep=()) -> dict:
    import cv2

    strength = max(1, min(10, int(strength)))
    points = points_of(keep)

    boxes, fps, w, h = _detect_all(src)
    found = sum(1 for b in boxes if b)
    people: list[Track] = []
    kept: set[int] = set()
    drift = None
    if points:
        people = follow(boxes, fps)
        kept = kept_tracks(people, points, fps, w, h)
        sizes = [float(np.median([v[2] for v in t.at.values()])) for t in people]
        log(f"얼굴 {len(people)}개를 따라갔습니다: {len(kept)}개는 남기고 {len(people) - len(kept)}개는 가립니다")
        drift = camera_drift(src, w, h, log) if len(people) > len(kept) else None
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
        if points:
            fr = hide_others(fr, i, people, kept, sizes, window=window, scale=scale, mode=mode, strength=strength, count=len(boxes),
                             reach=len(boxes) if fill_all else int(fps * 1.5), fps=fps, drift=drift)
        else:
            for (x0, y0, x1, y1) in _regions(boxes, i, window, scale, w, h):
                fr[y0:y1, x0:x1] = _mash(fr[y0:y1, x0:x1], mode, _block_of(x1 - x0, mode, strength))
        enc.stdin.write(np.ascontiguousarray(fr).tobytes())
        i += 1
    cap.release()
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg 인코딩 실패")
    return {"frames": len(boxes), "detected": found, "covered": covered, **({"people": len(people), "kept": len(kept)} if points else {})}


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
    ap.add_argument("--keep", action="append", default=[], metavar="가로,세로@초",
                    help="이 자리(0~1)에 있는 얼굴은 가리지 않음. 여러 번 쓸 수 있음. 예: --keep 0.4,0.6@2")
    a = ap.parse_args(argv)
    res = hide_faces(Path(a.src), Path(a.dst), a.mode, a.scale, a.every_frame_fill, strength=a.strength, keep=a.keep)
    print(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
