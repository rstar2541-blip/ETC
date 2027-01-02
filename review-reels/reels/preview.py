"""구도 미리보기: 렌더하기 전에 컷마다 처음·가운데·끝 그림을 모아 본다 (plan_1.jpg, plan_2.jpg …).

왼쪽 위 숫자 = 컷 번호 · 완성본의 시각 · 원본의 시각. 노란 띠 = 자막 자리, 하늘색 띠 = 제목이 뜨는 자리(그 컷에 제목이 있을 때만).
얼굴이나 상품이 띠에 걸리면 edit.json 의 zoom · focus · frame 을 고치고 다시 본다. 본편 렌더보다 훨씬 빠르다.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from .compositor import frame_at, plan_views
from .config import FPS, Canvas
from .media import Media
from .subtitles import LAYOUTS
from .timeline import Timeline

TALL = 480            # 그림 하나의 높이
PER_PAGE = 12         # 한 장에 담는 컷


def _band(im: np.ndarray, y: float, half: float, color) -> None:
    h, w = im.shape[:2]
    for v in (y - half, y + half):
        cv2.line(im, (0, int(v * h)), (w, int(v * h)), color, 1, cv2.LINE_AA)


def storyboard(tl: Timeline, media: list[Media], cv: Canvas, folder: Path, per_page: int = PER_PAGE) -> list[Path]:
    """컷마다 그림을 뽑아 붙인다. 만든 그림 파일들."""
    small = cv.full.scaled(TALL / cv.full.h)
    views = plan_views(tl, media, small, {})
    L = LAYOUTS[cv.layout]
    heads = [(b.start, b.end) for b in tl.badges if b.kind == "title"] + ([(0.0, tl.title_until or 3.0)] if tl.title else [])

    def draw(i: int) -> np.ndarray:
        s, v = tl.shots[i], views[i]
        ks = [s.frames // 2] if s.frames < 0.7 * FPS else [int(s.frames * q) for q in (0.06, 0.5, 0.94)]
        pics = []
        for k in ks:
            im = frame_at(s, media[s.media], v, small, k).copy()
            t = s.t0 + k / FPS
            _band(im, L.sub_y / L.h, 0.62 * L.sub_size / L.h, (0, 215, 255))
            if any(a <= t <= b for a, b in heads):
                _band(im, (L.title_margin + 1.3 * L.title_size) / L.h, 1.35 * L.title_size / L.h, (255, 200, 60))
            cv2.rectangle(im, (0, 0), (im.shape[1], 19), (0, 0, 0), -1)
            cv2.putText(im, f"{i + 1}  {t:.1f}s" + (f"  src {s.src_in + k / FPS * s.speed:.1f}" if media[s.media].kind == "video" else ""), (4, 14),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
            pics.append(im)
        pics += [np.zeros_like(pics[0])] * (3 - len(pics))
        return np.hstack([*pics, np.full((pics[0].shape[0], 6, 3), 60, np.uint8)])

    with ThreadPoolExecutor(4) as ex:
        cells = list(ex.map(draw, range(len(tl.shots))))
    cols = 3 if cv.vertical else 1
    for old in folder.glob("plan_*.jpg"):
        old.unlink()
    out = []
    for n, a in enumerate(range(0, len(cells), per_page), 1):
        page = cells[a:a + per_page]
        page += [np.zeros_like(page[0])] * (-len(page) % cols)
        p = folder / f"plan_{n}.jpg"
        p.write_bytes(cv2.imencode(".jpg", np.vstack([np.hstack(page[j:j + cols]) for j in range(0, len(page), cols)]),
                                   [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes())
        out.append(p)
    return out
