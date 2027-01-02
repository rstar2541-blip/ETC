"""사진·영상 불러오기.

- 사진: EXIF 회전, HEIC, 넓은 색역(Display P3) → sRGB, 투명 배경 처리 후 중요한 영역·얼굴 찾기
  앨범을 찍은 사진은 반듯하게 펴고, 네컷 사진은 칸마다 나눈다 (prints)
- 영상: vision.scan_video 로 흔들림·초점·얼굴·장면 전환을 재서 쓸 만한 구간을 미리 알아 둔다
"""

from __future__ import annotations

import hashlib
import io
import json
import pickle
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import ff, prints, vision
from .config import IMAGE_EXTS, VIDEO_EXTS, ensure_dir

try:  # 아이폰 HEIC 사진 지원 (선택)
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover
    pass

from PIL import Image, ImageCms, ImageOps

MAX_PHOTO = 4096


@dataclass
class Media:
    index: int
    src: Path                 # 사용자가 준 원본
    path: Path                # 편집에 쓰는 파일 (사진은 정리한 JPEG, 영상은 원본)
    kind: str                 # "image" | "video"
    width: int
    height: int
    duration: float = 0.0
    has_audio: bool = False
    center: tuple[float, float] = (0.5, 0.5)   # 시선이 가야 할 점
    has_face: bool = False
    faces: list[tuple[float, float, float, float]] = field(default_factory=list)
    imp: np.ndarray | None = None              # 중요도 지도 (GRID×GRID)
    tone: np.ndarray | None = None             # 밝기 2·50·98%, 평균 B G R
    info: ff.VideoInfo | None = None
    scan: vision.Scan | None = None
    grade: float = 1.0                         # 0~1 쓸 만한 정도
    flaw: str = ""                             # 문제가 있으면 이유
    preview: Path | None = None
    keyframes: list[Path] = field(default_factory=list)
    keytimes: list[float] = field(default_factory=list)
    created: str = ""                          # 촬영 시각 (있으면)
    side: int = 0                              # 옆으로 누운 소재로 보이면 바로 세울 방향 (시계 방향 90도 횟수)
    origin: int = -1                           # 사용자가 준 몇 번째 파일인지 (0부터). 네컷 사진은 여러 소재가 한 파일에서 나온다
    paper: str = ""                            # "album" = 앨범을 찍은 옛 사진, "strip" = 네컷 사진의 한 칸, "frame" = 단색 테두리를 잘라 낸 사진
    backdrop: np.ndarray | None = None         # 뒤에 흐리게 깔 그림. 네컷 사진은 칸이 바뀌어도 배경이 그대로여야 한다
    motion: object = field(default=None, repr=False)      # 사진에 입힐 입체 움직임 (depth_move.Motion · Wan 2.2)
    _burned: object = field(default=False, repr=False)

    @property
    def burned(self) -> vision.BurnedText | None:
        """화면에 이미 박혀 있는 자막 (처음 물어볼 때 한 번만 잰다)."""
        if self._burned is False:
            self._burned = vision.burned_text(self.path, self.info) if self.kind == "video" and self.info else None
        return self._burned

    @property
    def cuts(self) -> list[float]:
        """파일 안에서 화면이 바뀌는 시각들."""
        return self.scan.cuts if self.scan is not None else []

    def scene_at(self, t: float) -> tuple[float, float]:
        """t초가 속한 원본 장면의 (처음, 끝). 끝은 다음 장면이 시작되는 시각."""
        i = bisect_right(self.cuts, t)
        return (self.cuts[i - 1] if i else 0.0), (self.cuts[i] if i < len(self.cuts) else self.duration)

    @property
    def aspect(self) -> float:
        return self.width / max(1, self.height)

    @property
    def fps(self) -> float:
        return self.info.fps if self.info else 30.0

    def describe(self) -> str:
        if self.kind == "video":
            extra = f", {self.flaw}" if self.flaw else ""
            return f"동영상 {self.duration:.1f}초 ({self.width}x{self.height}{extra})"
        return f"사진 ({self.width}x{self.height})"

    def map_over(self, a: float = 0.0, b: float = 0.0) -> np.ndarray:
        if self.scan is not None:
            return self.scan.map_over(a, b)
        return self.imp if self.imp is not None else np.full((vision.GRID, vision.GRID), 1 / vision.GRID ** 2, np.float32)

    def faces_over(self, a: float = 0.0, b: float = 0.0) -> list:
        return self.scan.faces_over(a, b) if self.scan is not None else self.faces

    def tone_over(self, a: float = 0.0, b: float = 0.0) -> np.ndarray | None:
        if self.scan is not None:
            return self.scan.tone[self.scan.sidx(a, b)].mean(axis=0) if len(self.scan.tone) else None
        return self.tone


# ---------------------------------------------------------------- 사진

def _to_srgb(im: Image.Image) -> Image.Image:
    """아이폰 사진(Display P3) 등 색 프로파일이 있으면 sRGB 로. 안 하면 색이 탁하게 나온다."""
    icc = im.info.get("icc_profile")
    if not icc or im.mode not in ("RGB", "RGBA", "L", "CMYK"):
        return im
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        name = (ImageCms.getProfileDescription(src) or "").lower()
        if "srgb" in name:
            return im
        return ImageCms.profileToProfile(im, src, ImageCms.createProfile("sRGB"), outputMode="RGB",
                                         renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
    except Exception:
        return im


def load_photo(src: Path) -> Image.Image:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        icc_ready = _to_srgb(im)
        im = icc_ready
        if im.mode in ("RGBA", "LA", "P", "PA"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((MAX_PHOTO, MAX_PHOTO), Image.LANCZOS)
        im.info.pop("icc_profile", None)
        return im.copy()


def _photo_time(src: Path) -> str:
    try:
        with Image.open(src) as im:
            ex = im.getexif()
            t = ex.get_ifd(0x8769).get(0x9003) or ex.get(0x0132)
        return str(t or "")
    except Exception:
        return ""


def _prepare_image(idx: int, src: Path, out_dir: Path, turn: int = 0, quad: np.ndarray | None = None,
                   box: tuple[int, int, int, int] | None = None) -> Media:
    """quad = 앨범 속 사진의 네 모서리(반듯하게 편다), box = 네컷 사진에서 잘라 쓸 칸."""
    im = load_photo(src)
    if box is not None:
        im = im.crop(box)
    if quad is not None:
        im = Image.fromarray(prints.flatten(np.asarray(im), quad))
    if turn % 4:
        im = im.rotate(-90 * (turn % 4), expand=True)
    path = out_dir / f"m{idx:02d}.jpg"
    im.save(path, "JPEG", quality=95, subsampling=0)
    prev = im.copy()
    prev.thumbnail((768, 768), Image.LANCZOS)
    preview = out_dir / f"m{idx:02d}_preview.jpg"
    prev.save(preview, "JPEG", quality=82)
    small = im.copy()
    small.thumbnail((640, 640), Image.LANCZOS)
    bgr = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR)
    faces = vision.find_faces(bgr)
    imp = vision.importance_map(bgr, faces)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    tone = np.array([*np.percentile(gray, [2, 50, 98]), *bgr.reshape(-1, 3).mean(axis=0)])
    small_side = min(im.width, im.height)
    flaw = "해상도가 낮음" if small_side < 480 else ""
    return Media(idx, src, path, "image", im.width, im.height, center=vision.focus_point(imp, faces),
                 has_face=bool(faces), faces=faces, imp=imp, tone=tone, grade=0.6 if flaw else 1.0, flaw=flaw,
                 preview=preview, keyframes=[preview], created=_photo_time(src))


# ---------------------------------------------------------------- 영상

def grab_frame(path: Path, t: float, out: Path, box: int = 768, info: ff.VideoInfo | None = None) -> Path:
    """t초의 한 장면을 긴 변 box 크기 JPEG 로 (HDR·회전 처리 포함)."""
    info = info or ff.video_info(path)
    s = min(1.0, box / max(info.width, info.height))
    w, h = max(2, int(info.width * s / 2) * 2), max(2, int(info.height * s / 2) * 2)
    fr = None
    for back in (0.0, 0.2, 0.6):
        with ff.FrameReader(path, info, w, h, max(0.0, t - back), 0.5) as rd:
            fr = rd.read()
        if fr is not None:
            break
    if fr is None:
        raise ff.FFmpegError(f"프레임을 읽지 못했습니다: {path.name} ({t:.1f}초)")
    out.write_bytes(cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes())
    return out


def looks_sideways(m: Media) -> int:
    """옆으로 누운 영상인지 얼굴 방향으로 짐작한다 (0 = 똑바름, 아니면 바로 세울 방향: 시계 방향 90도 횟수).

    누워 있는 사람(아기)을 찍은 것일 수도 있어 알려 주기만 하고 멋대로 돌리지 않는다."""
    if m.scan is None or not m.scan.thumbs or m.info is None:
        return 0
    turns = [None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE]

    def faces(pics) -> list[float]:
        return [sum(vision.upright_faces(im if how is None else cv2.rotate(im, how)) for im in pics) for how in turns]

    small = [im for _, im in m.scan.thumbs[:: max(1, round(len(m.scan.thumbs) / 12))]]
    v = faces(small)
    if max(v[1:]) < max(1.5, 0.2 * len(small), 1.6 * v[0]):        # 의심스러울 때만 큰 그림으로 다시 본다
        return 0
    w, h = vision.analysis_size(m.width, m.height, 640)
    big = []
    for t in np.linspace(0.04, 0.96, 12) * m.duration:
        with ff.FrameReader(m.src, m.info, w, h, float(t), 0.2, threads=1, flags="area") as rd:
            fr = rd.read()
        if fr is not None:
            big.append(fr)
    v = faces(big)
    best = int(np.argmax(v))
    return best if best and v[best] >= max(1.5, 0.45 * len(big), 2.5 * v[0], 2.0 * sorted(v)[-2]) else 0


def _prepare_video(idx: int, src: Path, out_dir: Path, turn: int = 0) -> Media:
    info = ff.video_info(src)
    if turn % 4:
        info = ff.turned(info, turn)
    scan = vision.scan_video(src, info)
    dur = min(info.duration, float(scan.t[-1]) + 1.0 / scan.fps) if info.duration > 0 else float(scan.t[-1])
    grade, flaw = vision.clip_grade(scan, dur)
    # 대표 장면: 좋은 구간들의 가운데 (시간 순)
    wins = vision.best_windows(scan, dur, min(1.6, max(0.4, dur * 0.5)), limit=3)
    times = sorted((w.start + w.end) / 2 for w in wins) or [dur / 2]
    keyframes, keytimes = [], []
    for k, t in enumerate(times):
        try:
            keyframes.append(grab_frame(src, min(t, max(0.0, dur - 0.1)), out_dir / f"m{idx:02d}_key{k}.jpg", info=info))
            keytimes.append(round(t, 2))
        except ff.FFmpegError:
            continue
    whole = scan.map_over(0, dur)
    faces = [fs[0] for fs in scan.faces if fs]
    return Media(idx, src, src, "video", info.width, info.height, duration=dur, has_audio=info.has_audio,
                 center=vision.focus_point(whole, faces[:1]), has_face=scan.face_ratio(0, dur) > 0.3, faces=faces[:1],
                 imp=whole, tone=scan.tone.mean(axis=0) if len(scan.tone) else None, info=info, scan=scan,
                 grade=grade, flaw=flaw, preview=keyframes[0] if keyframes else None, keyframes=keyframes,
                 keytimes=keytimes, created=info.created)


def write_sheet(m: Media, out: Path) -> Path | None:
    """영상 하나를 시간 순서로 펼친 그림 (칸마다 시각을 적는다). Claude 나 사람이 컷을 고를 때 본다."""
    if m.scan is None or not m.scan.thumbs:
        return None
    cols = 4 if m.width >= m.height else 6
    w = 1200 // cols
    pics = []
    for t, im in m.scan.thumbs:
        im = cv2.resize(im, (w, max(2, int(round(w * im.shape[0] / im.shape[1])))), interpolation=cv2.INTER_AREA)
        cv2.rectangle(im, (0, 0), (74, 24), (0, 0, 0), -1)
        cv2.putText(im, f"{t:.1f}s", (5, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        pics.append(im)
    while len(pics) % cols:
        pics.append(np.zeros_like(pics[0]))
    sheet = np.vstack([np.hstack(pics[i:i + cols]) for i in range(0, len(pics), cols)])
    out.write_bytes(cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes())
    return out


def write_media_report(media: list[Media], out: Path) -> Path:
    """소재마다 알아낸 것(media.json): 길이·화질·얼굴·좋은 구간·장면 전환."""
    rows = []
    for m in media:
        r = {"number": m.index + 1, "index": m.index, "name": m.src.name, "kind": m.kind, "width": m.width, "height": m.height,
             "grade": round(m.grade, 2)}
        if m.flaw:
            r["flaw"] = m.flaw
        if m.created:
            r["created"] = m.created
        if m.kind == "video" and m.scan is not None:
            best = vision.best_windows(m.scan, m.duration, min(2.4, max(0.5, m.duration * 0.6)), limit=5)
            r.update(seconds=round(m.duration, 2), has_audio=m.has_audio, faces=round(m.scan.face_ratio(0, m.duration), 2),
                     sheet=f"m{m.index:02d}_sheet.jpg", scene_changes=[round(c, 2) for c in m.cuts],
                     good=[{"from": round(w.start, 1), "to": round(w.end, 1), "score": round(w.score, 2)} for w in best])
        else:
            r["faces"] = len(m.faces)
        rows.append(r)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _renumber(m: Media, new: int) -> None:
    """앞의 파일을 읽지 못해 번호가 당겨지면 미리보기 파일 이름도 같이 바꾼다."""
    old, m.index = m.index, new
    if old == new:
        return

    def moved(p: Path | None) -> Path | None:
        if p is None or not p.name.startswith(f"m{old:02d}"):
            return p
        return p.replace(p.with_name(f"m{new:02d}" + p.name[len(f"m{old:02d}"):]))

    if m.kind == "image":
        m.path = moved(m.path)
    was = m.preview
    keys = [moved(p) if p != was else p for p in m.keyframes]
    m.preview = moved(was)
    m.keyframes = [m.preview if p == was else p for p in keys]


# ---------------------------------------------------------------- 분석 결과 저장 (고쳐서 다시 만들 때 또 재지 않게)

class _OwnOnly(pickle.Unpickler):
    """우리가 저장한 자료형만 읽는다. 다른 것이 들어 있으면 실행하지 않고 버린다."""
    NUMPY = {"_reconstruct", "ndarray", "dtype", "scalar", "_frombuffer"}
    OWN = {"reels.media": {"Media"}, "reels.vision": {"Scan", "BurnedText"}, "reels.ff": {"VideoInfo"}}
    PATHS = {"Path", "PosixPath", "WindowsPath"}

    def find_class(self, module, name):
        if (module.split(".")[0] == "numpy" and name in self.NUMPY) or name in self.OWN.get(module, ()) or \
                (module.split(".")[0] == "pathlib" and name in self.PATHS):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"{module}.{name}")


def _key(jobs: list[tuple[int, Path]], turns: dict[int, int], paper: bool) -> str:
    """같은 파일들을 같은 분석 코드로 재는지 알아보는 값."""
    h = hashlib.sha256(str(paper).encode())
    for f in (Path(__file__), Path(vision.__file__), Path(ff.__file__), Path(prints.__file__)):
        h.update(f.read_bytes())
    for i, p in jobs:
        st = p.stat() if p.exists() else None
        h.update(f"{i}|{p.resolve()}|{st and (st.st_size, st.st_mtime_ns)}|{turns.get(i, 0)}".encode())
    return h.hexdigest()


def _load_items(file: Path, key: str) -> list[Media] | None:
    try:
        with file.open("rb") as f:
            got_key, items = _OwnOnly(f).load()
        files = [p for m in items for p in (m.path, m.preview, *m.keyframes) if p is not None]
        return items if got_key == key and all(p.exists() for p in files) else None
    except Exception:
        return None


def _save_items(file: Path, key: str, items: list[Media]) -> None:
    thumbs = {m.index: m.scan.thumbs for m in items if m.scan is not None}
    try:
        for m in items:
            if m.scan is not None:
                m.scan.thumbs = []                         # 그림은 mNN_sheet.jpg 로 이미 남겼다
        file.write_bytes(pickle.dumps((key, items), protocol=5))
    except OSError:
        pass
    finally:
        for m in items:
            if m.scan is not None:
                m.scan.thumbs = thumbs[m.index]


_PAPER = {"album": " · 앨범 사진을 반듯하게", "strip": " · 네컷 사진의 한 칸", "frame": " · 테두리를 잘라 냄", "": ""}


def _say(m: Media, log, many: bool = True) -> None:
    log(f"[{m.index + 1}] {m.src.name}: {'영상 %.1f초' % m.duration if m.kind == 'video' else '사진'} {m.width}×{m.height}"
        + _PAPER[m.paper] + (f" · ⚠ {m.flaw}" if m.flaw else ""))
    if m.side:
        log(f"⚠ {m.index + 1}번 {m.src.name}: 옆으로 누운 {'영상' if m.kind == 'video' else '사진'}처럼 보입니다. 맞다면 "
            f"'--turn {f'{m.origin + 1}:' if many else ''}{m.side * 90}' (info.txt 는 '회전: …')를 넣고 다시 실행하세요.")


def prepare_media(paths: list[Path], work_dir: Path, log=print, turns: dict[int, int] | None = None, paper: bool = False) -> list[Media]:
    """소재를 읽고 잰다. turns = {준 파일 번호(0부터): 시계 방향 90도 횟수} 로 누운 소재를 세운다.
    paper = 앨범을 찍은 사진은 펴고 세우고, 네컷 사진은 나눈다 (리뷰에서는 제품 사진을 건드리지 않게 끈다)."""
    out_dir = ensure_dir(Path(work_dir) / "media")
    turns = turns or {}
    jobs = []
    for p in paths:
        ext = Path(p).suffix.lower()
        if ext in IMAGE_EXTS | VIDEO_EXTS:
            jobs.append((len(jobs), Path(p)))
        else:
            log(f"지원하지 않는 형식이라 건너뜀: {Path(p).name}")
    if not jobs:
        raise ValueError("사용할 수 있는 사진·영상이 없습니다.")
    store, key = out_dir / "analysis.bin", _key(jobs, turns, paper)
    items = _load_items(store, key)
    if items:
        for m in items:
            _say(m, log, len(jobs) > 1)
        log("소재가 그대로라 지난번 분석을 다시 씁니다")
        return items

    def glance(todo: list, near_album: bool = False) -> dict[int, prints.Sheet]:
        def look(job):
            try:
                return prints.look(cv2.cvtColor(np.asarray(load_photo(job[1])), cv2.COLOR_RGB2BGR), near_album)
            except Exception:                              # 읽지 못하는 파일은 아래에서 알린다
                return None
        return {i: s for (i, _), s in zip(todo, ff.parallel(look, todo, workers=min(3, ff.cpu_count()))) if s is not None}

    photos = [j for j in jobs if paper and j[1].suffix.lower() in IMAGE_EXTS]
    sheets = glance(photos)
    if sum(s.quad is not None and not s.framed for s in sheets.values()) >= 2:                # 앨범을 여러 장 찍었으면 여백이 조금만 보이는 장도 다시 본다
        sheets.update(glance([j for j in photos if j[0] in sheets and sheets[j[0]].quad is None and not sheets[j[0]].boxes], True))
    upright, album, maybe = prints.settle(sheets)
    todo = []                                              # (준 파일 번호, 파일, 네컷의 몇 번째 칸)
    for i, p in jobs:
        boxes = sheets[i].boxes if i in sheets else []
        todo += [(i, p, k) for k in range(len(boxes))] or [(i, p, None)]

    def one(job):
        n, (i, p, part) = job
        try:
            if p.suffix.lower() in VIDEO_EXTS:
                m = _prepare_video(n, p, out_dir, turns.get(i, 0))
                m.side = 0 if turns.get(i) else looks_sideways(m)
            elif part is not None:
                m = _prepare_image(n, p, out_dir, turns.get(i, 0), box=sheets[i].boxes[part])
                m.src, m.paper = p.with_name(f"{p.stem}-{part + 1}{p.suffix}"), "strip"
            else:
                m = _prepare_image(n, p, out_dir, turns.get(i, upright.get(i, 0)), quad=sheets[i].quad if i in sheets else None)
                m.side = 0 if turns.get(i) else maybe.get(i, 0)
                if i in album:                             # 파일의 시각은 앨범을 다시 찍은 때라 쓸모가 없다
                    m.paper, m.created = "album", ""
                elif i in sheets and sheets[i].framed:
                    m.paper = "frame"
            m.origin = i
            return m
        except Exception as e:  # 깨진 파일 하나 때문에 전체가 멈추지 않게
            return p, e

    items = []
    for r in ff.parallel(one, list(enumerate(todo)), workers=min(3, ff.cpu_count())):
        if isinstance(r, tuple):
            log(f"⚠ 읽을 수 없어 건너뜀: {r[0].name} ({str(r[1]).splitlines()[0][:100]})")
            continue
        _renumber(r, len(items))
        items.append(r)
        _say(r, log, len(jobs) > 1)
    for i in {m.origin for m in items if m.paper == "strip"}:
        parts = [m for m in items if m.origin == i]
        mean = np.mean([cv2.resize(cv2.imread(str(m.preview)), (160, 120), interpolation=cv2.INTER_AREA).astype(np.float32) for m in parts], axis=0)
        for m in parts:
            m.backdrop = mean.astype(np.uint8)
    if upright:
        log(f"누워 있던 앨범 사진 {len(upright)}장을 바로 세웠습니다")
    if not items:
        raise ValueError("사용할 수 있는 사진·영상이 없습니다.")
    for m in items:
        write_sheet(m, out_dir / f"m{m.index:02d}_sheet.jpg")
    write_media_report(items, out_dir / "media.json")
    _save_items(store, key, items)
    return items
