"""합성기: 타임라인을 한 프레임씩 그려 영상으로 만든다.

원본 프레임 → (필요하면 광류로 사이 프레임 만들기) → 카메라 행렬 한 번에 적용 → 색 맞춤 → 전환 → 자막 → 인코딩
"""

from __future__ import annotations

import queue
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import ff
from .camera import Path4, View, measure_path, plan_view
from .config import LOOKS, Canvas
from .media import Media
from .timeline import FPS, Shot, Timeline

# 품질: final = 올리는 본편, draft = 절반 크기 빠른 미리보기
# 본편은 화질을 먼저 지키되 초당 10Mb 까지만 (인스타·유튜브가 다시 압축하는 크기의 두 배. 잡티 많은 폰 영상이 쓸데없이 커지지 않게)
FINAL_ENC = {"final": ["-preset", "slow", "-crf", "18", "-maxrate", "10M", "-bufsize", "20M"], "draft": ["-preset", "veryfast", "-crf", "26"]}


# ---------------------------------------------------------------- 사이 프레임 만들기 (슬로모션·늘린 영상)

class Interpolator:
    """두 프레임 사이의 그림을 움직임을 따라 만든다. 믿기 어려운 곳은 섞거나 가까운 프레임을 쓴다."""

    def __init__(self):
        self.dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self.key = None

    def _prepare(self, a, b, key):
        if self.key == key:
            return
        h, w = a.shape[:2]
        k = min(1.0, 400 / max(h, w))
        sz = (max(16, int(w * k)), max(16, int(h * k)))
        ga = cv2.cvtColor(cv2.resize(a, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(b, sz, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        fab, fba = self.dis.calc(ga, gb, None), self.dis.calc(gb, ga, None)
        yy, xx = np.mgrid[0:sz[1], 0:sz[0]].astype(np.float32)
        back = cv2.remap(fba, xx + fab[..., 0], yy + fab[..., 1], cv2.INTER_LINEAR)
        err = np.linalg.norm(fab + back, axis=2)
        mag = np.linalg.norm(fab, axis=2)
        bad = float((err > 1.5 + 0.15 * mag).mean())
        up = np.float32([w / sz[0], h / sz[1]])
        self.fab = cv2.resize(fab, (w, h), interpolation=cv2.INTER_LINEAR) * up
        self.fba = cv2.resize(fba, (w, h), interpolation=cv2.INTER_LINEAR) * up
        self.ok = bad < 0.35
        self.same = float(np.percentile(mag, 95)) < 0.05
        self.grid = np.mgrid[0:h, 0:w].astype(np.float32)
        self.key = key

    def between(self, a: np.ndarray, b: np.ndarray, f: float, key) -> np.ndarray:
        self._prepare(a, b, key)
        if self.same:
            return a if f < 0.5 else b
        if not self.ok:                                  # 움직임을 못 믿으면 가까운 프레임
            return a if f < 0.5 else b
        yy, xx = self.grid
        fa = -(1 - f) * f * self.fab + f * f * self.fba
        fb = (1 - f) ** 2 * self.fab - f * (1 - f) * self.fba
        wa = cv2.remap(a, xx + fa[..., 0], yy + fa[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        wb = cv2.remap(b, xx + fb[..., 0], yy + fb[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return cv2.addWeighted(wa, 1 - f, wb, f, 0)


class VideoSource:
    """원본 영상에서 t초의 그림을 순서대로 꺼낸다."""

    def __init__(self, m: Media, dec: tuple[int, int], t0: float, t1: float, smooth: bool, sharpen: float):
        self.fps, self.t0 = m.fps, t0
        self.smooth = smooth
        self.dedupe = m.scan is not None and m.scan.dup_ratio > 0.2
        self.rd = ff.FrameReader(m.path, m.info, dec[0], dec[1], t0, t1 - t0 + 6 / m.fps, sharpen=sharpen)
        self.n = -1
        self.buf: list[tuple[int, np.ndarray]] = []      # (프레임 번호, 그림) 최근 두 장
        self.done = False
        self.ip = Interpolator() if smooth else None

    def _next(self) -> bool:
        while not self.done:
            fr = self.rd.read()
            if fr is None:
                self.done = True
                return False
            self.n += 1
            if self.dedupe and self.buf:
                a, b = self.buf[-1][1][::8, ::8], fr[::8, ::8]
                if float(cv2.absdiff(a, b).mean()) < 0.35:   # 같은 그림이 반복된 프레임은 건너뛴다
                    continue
            self.buf.append((self.n, fr))
            del self.buf[:-2]
            return True
        return False

    def at(self, t: float) -> np.ndarray:
        x = max(0.0, (t - self.t0) * self.fps)
        want = x if self.smooth else round(x)
        while not self.buf or self.buf[-1][0] < want - 1e-3:
            if not self._next():
                break
        if not self.buf:
            raise ff.FFmpegError("영상 구간에서 프레임을 읽지 못했습니다.")
        if len(self.buf) == 1 or want >= self.buf[-1][0] - 1e-3:
            return self.buf[-1][1]
        (ia, a), (ib, b) = self.buf
        f = (want - ia) / (ib - ia)
        if not self.smooth or f <= 0.06 or ib - ia > 0.34 * self.fps:
            return a if f < 0.5 else b
        if f >= 0.94:
            return b
        return self.ip.between(a, b, float(f), (ia, ib))

    def close(self):
        self.rd.close()


# ---------------------------------------------------------------- 컷 하나 그리기

def _tone_lut(shot: Shot) -> np.ndarray | None:
    if max(abs(g - 1) for g in shot.gain) < 0.004 and abs(shot.gamma - 1) < 0.004:
        return None
    x = np.arange(256) / 255.0
    lut = np.stack([np.clip(np.power(np.clip(x * g, 0, 1), 1 / shot.gamma), 0, 1) * 255 for g in shot.gain], axis=1)
    return np.round(lut).astype(np.uint8).reshape(256, 1, 3)


_noise = None


def _dither(shape) -> np.ndarray:
    """흐린 배경의 색 띠(밴딩)를 막는 아주 약한 잡음."""
    global _noise
    if _noise is None or _noise.shape[:2] != shape[:2]:
        rng = np.random.default_rng(7)
        _noise = ((rng.random(shape[:2]) + rng.random(shape[:2]) - 1) * 1.2).astype(np.float32)[..., None]
    return _noise


class Background:
    """전체 보이기(fit)일 때 뒤에 까는 흐린 배경. 시간 방향으로도 부드럽게 해서 깜빡이지 않는다."""

    def __init__(self, cv: Canvas, text: tuple[float, float] | None = None):
        self.cv, self.acc = cv, None
        self.rows = (0.0, 1.0)                           # 배경으로 쓸 줄 범위 (이미 박힌 자막 띠는 뺀다)
        if text is not None:
            top, bottom = text
            self.rows = (0.0, max(0.2, top - 0.02)) if top >= 1 - bottom else (min(0.8, bottom + 0.02), 1.0)
        self.sz = (96, int(96 * cv.h / cv.w)) if cv.h >= cv.w else (int(96 * cv.w / cv.h), 96)

    def draw(self, fr: np.ndarray) -> np.ndarray:
        a, b = (int(v * fr.shape[0]) for v in self.rows)
        fr = fr[a:b]
        h, w = fr.shape[:2]
        r = self.cv.w / self.cv.h
        cw, ch = (int(h * r), h) if w / h > r else (w, int(w / r))
        x, y = (w - cw) // 2, (h - ch) // 2
        s = cv2.resize(fr[y:y + ch, x:x + cw], self.sz, interpolation=cv2.INTER_AREA).astype(np.float32)
        s = cv2.GaussianBlur(s, (0, 0), 7)
        self.acc = s if self.acc is None else self.acc * 0.85 + s * 0.15
        g = self.acc.mean(axis=2, keepdims=True)
        b = (g + (self.acc - g) * 1.1) * 0.62
        big = cv2.resize(b, (self.cv.w, self.cv.h), interpolation=cv2.INTER_CUBIC)
        return np.clip(big + _dither(big.shape), 0, 255).astype(np.uint8)


def _sharpen_for(scale: float) -> float:
    """크게 키운 그림은 살짝 또렷하게 (1.0배 = 0, 1.5배 = 0.35)."""
    return float(np.clip((scale - 1.0) * 0.7, 0, 0.45))


def shot_frames(shot: Shot, m: Media, view: View, cv: Canvas):
    """컷의 프레임을 순서대로 (전환 여분 포함) 만들어 내는 제너레이터."""
    x, y, rw, rh = view.region
    lut = _tone_lut(shot)
    burned = m._burned if view.mode == "fit" and m.kind == "video" else None      # 이미 재 둔 값만 쓴다
    bg = Background(cv, (burned.top, burned.bottom) if burned else None) if view.mode == "fit" else None
    interp = cv2.INTER_CUBIC if view.scale > 1.02 else cv2.INTER_LINEAR
    if m.kind == "video":
        step = m.fps * shot.speed / FPS
        smooth = step < 0.97 or (m.scan is not None and m.scan.dup_ratio > 0.2)
        src = VideoSource(m, view.dec, float(view.times[0]), float(view.times[-1]), smooth, _sharpen_for(view.scale))
    else:
        src = None
        img = cv2.imread(str(m.path), cv2.IMREAD_COLOR)
        if img is None:
            raise ff.FFmpegError(f"사진을 읽지 못했습니다: {m.src.name}")
        if (img.shape[1], img.shape[0]) != view.dec:
            img = cv2.resize(img, view.dec, interpolation=cv2.INTER_AREA)
        sh = _sharpen_for(view.scale)
        if sh > 0.02:
            img = cv2.addWeighted(img, 1 + sh, cv2.GaussianBlur(img, (0, 0), 1.4), -sh, 0)
        interp = cv2.INTER_CUBIC
    still = None
    try:
        for k in range(len(view.mats)):
            if src is not None:
                fr = src.at(float(view.times[k]))
            else:
                fr = img
            if view.turn is not None:
                out = m.motion.draw(fr, view.mats[k], (rw, rh), float(view.turn[k]))
            else:
                out = cv2.warpAffine(fr, view.mats[k], (rw, rh), flags=interp, borderMode=cv2.BORDER_REPLICATE)
            if lut is not None:
                out = cv2.LUT(out, lut)
            if bg is not None:
                if src is not None or still is None:
                    back = fr if m.backdrop is None else m.backdrop
                    still = bg.draw(back if lut is None else cv2.LUT(back, lut))
                full = still.copy()
                full[y:y + rh, x:x + rw] = out
                out = full
            yield out
    finally:
        if src is not None:
            src.close()


def frame_at(shot: Shot, m: Media, view: View, cv: Canvas, k: int) -> np.ndarray:
    """컷의 k번째 프레임 한 장만 그린다 (엔딩 배경·검수용)."""
    k = int(np.clip(k, 0, len(view.mats) - 1))
    one = View(view.mode, view.region, view.dec, view.mats[k:k + 1], view.times[k:k + 1], view.scale,
               turn=None if view.turn is None else view.turn[k:k + 1])
    gen = shot_frames(shot, m, one, cv)
    try:
        return next(gen)
    finally:
        gen.close()


class Prefetch:
    """컷을 미리 그려 두는 스레드. 다음 컷의 첫 프레임을 기다리느라 멈추지 않는다."""

    def __init__(self, gen, size: int = 8):
        self.q: queue.Queue = queue.Queue(maxsize=size)
        self.stop = threading.Event()
        self.th = threading.Thread(target=self._run, args=(gen,), daemon=True)
        self.th.start()

    def _put(self, item) -> bool:
        while not self.stop.is_set():
            try:
                self.q.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def _run(self, gen):
        try:
            for fr in gen:
                if not self._put(fr):
                    break
        except Exception as e:
            self._put(e)
        else:
            self._put(None)
        finally:
            gen.close()

    def get(self):
        r = self.q.get(timeout=180)
        if isinstance(r, Exception):
            raise r
        return r

    def close(self):
        self.stop.set()
        self.th.join(timeout=5)


# ---------------------------------------------------------------- 전환

_SQ = (np.arange(256, dtype=np.float32) / 255.0) ** 2


def _smooth(w: float) -> float:
    return w * w * (3 - 2 * w)


def blend(a: np.ndarray, b: np.ndarray, w: float) -> np.ndarray:
    """빛의 양 기준으로 섞는 디졸브 (그냥 섞으면 중간이 칙칙해진다)."""
    fa, fb = cv2.LUT(a, _SQ), cv2.LUT(b, _SQ)
    return cv2.convertScaleAbs(cv2.sqrt(cv2.addWeighted(fa, 1 - w, fb, w, 0)), alpha=255.0)


def _push(a: np.ndarray, b: np.ndarray, u: float, du: float, kind: str) -> np.ndarray:
    """화면 밀기 + 움직인 만큼의 모션 블러."""
    h, w = a.shape[:2]
    vert = kind == "push_up"
    size = h if vert else w
    off = int(round(_smooth(u) * size))
    if kind == "push_right":
        pair, start = np.concatenate([b, a], axis=1), w - off
        out = pair[:, start:start + w]
    elif vert:
        out = np.concatenate([a, b], axis=0)[off:off + h]
    else:
        out = np.concatenate([a, b], axis=1)[:, off:off + w]
    v = abs(_smooth(min(1.0, u + du / 2)) - _smooth(max(0.0, u - du / 2))) * size
    k = int(v * 0.5) | 1
    if k >= 3:
        out = cv2.blur(np.ascontiguousarray(out), (1, k) if vert else (k, 1), borderType=cv2.BORDER_REPLICATE)
    return out


_morph_tool = threading.local()


def _morph(a: np.ndarray, b: np.ndarray, w: float) -> np.ndarray:
    """말하는 사람의 점프컷 잇기: 앞뒤 화면의 움직임을 따라가며 한 그림처럼 옮겨 간다. 못 믿으면 그냥 컷."""
    ip = getattr(_morph_tool, "ip", None)
    if ip is None:
        ip = _morph_tool.ip = Interpolator()
    ip.key = None                                        # 매 프레임 앞뒤 그림이 바뀌므로 새로 잰다
    return ip.between(np.ascontiguousarray(a), np.ascontiguousarray(b), w, object())


def transition(a, b, kind: str, k: int, n: int) -> np.ndarray:
    """k번째(0..n-1) 전환 프레임."""
    u = (k + 0.5) / n
    if kind == "morph":
        return _morph(a, b, _smooth(u))
    if kind.startswith("push"):
        return _push(a, b, u, 1.0 / n, kind)
    if kind == "dip":
        if u < 0.5:
            return cv2.convertScaleAbs(a, alpha=1 - _smooth(u * 2))
        return cv2.convertScaleAbs(b, alpha=_smooth(u * 2 - 1))
    return blend(a, b, _smooth(u))


# ---------------------------------------------------------------- 전체 렌더

@dataclass
class Look:
    look: str = "none"
    lut_name: str | None = None           # 작업 폴더 안의 단순한 파일 이름

    def filter(self) -> str:
        return f"lut3d=file={self.lut_name}" if self.lut_name else LOOKS.get(self.look or "none", "")


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def plan_views(tl: Timeline, media: list[Media], cv: Canvas, paths: dict[int, Path4 | None]) -> list[View]:
    def one(i: int, floor: float = 1.0) -> View:
        s = tl.shots[i]
        pre, post = tl.handles(i)
        return plan_view(s, media[s.media], cv, pre, post, paths.get(i), floor)

    out = [one(i) for i in range(len(tl.shots))]
    i = 0
    while i < len(out):                                   # 같은 촬영이 이어지는 컷들은 확대를 똑같이 (이음매에서 크기가 튀지 않게)
        j = i + 1
        while j < len(out) and tl.shots[j].link:
            j += 1
        z = [out[k].extra["extra_zoom"] for k in range(i, j)]
        if j - i > 1 and max(z) - min(z) > 0.004:
            for k in range(i, j):
                if z[k - i] < max(z) - 0.004:
                    out[k] = one(k, max(z))
        i = j
    return out


def measure_paths(tl: Timeline, media: list[Media]) -> dict[int, Path4 | None]:
    """손떨림을 보정할 컷마다 카메라 길을 잰다 (동시에 여러 개)."""
    jobs = []
    for i, s in enumerate(tl.shots):
        m = media[s.media]
        if m.kind != "video" or not s.stabilize:
            continue
        pre, post = tl.handles(i)
        a = max(0.0, s.src_in - pre / FPS * s.speed - 0.05)
        b = min(m.duration, s.src_in + (s.frames + post) / FPS * s.speed + 0.1)
        jobs.append((i, m, a, b - a))

    def one(j):
        try:
            return j[0], measure_path(j[1], j[2], j[3])
        except Exception:
            return j[0], None

    return dict(ff.parallel(one, jobs, workers=min(4, ff.cpu_count())))


def render_video(tl: Timeline, media: list[Media], views: list[View], cv: Canvas, out: Path, work: Path,
                 ass_name: str | None = None, fonts_dir: str | None = None, look: Look | None = None,
                 watermark: Path | None = None, quality: str = "final", progress=None,
                 outro: Path | None = None, outro_cross: int = 0) -> Path:
    """소리 없는 영상을 만든다. outro 가 있으면 마지막 outro_cross 프레임에 걸쳐 엔딩 카드로 부드럽게 넘어간다."""
    W, H = cv.w, cv.h
    total = tl.total_frames if outro else tl.frames
    vf = []
    if look and look.filter():
        vf.append(look.filter())
    chain = ",".join(vf) or "null"
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0"]
    graph = f"[0:v]{chain}[v0]"
    last = "v0"
    if watermark and Path(watermark).exists():
        args += ["-i", str(Path(watermark).resolve())]
        ww = _even(W * (0.20 if cv.vertical else 0.12))
        mx, my = (int(W * 0.042), int(H * 0.205)) if cv.vertical else (int(W * 0.021), int(H * 0.033))
        graph += (f";[1:v]scale={ww}:-2,format=rgba,colorchannelmixer=aa=0.7[wm];"
                  f"[{last}]format=rgb24[vr];[vr][wm]overlay=W-w-{mx}:{my}:format=rgb[v1]")
        last = "v1"
    tail = []
    if ass_name:                                          # 자막은 RGB 단계에서 그려 색이 정확하다
        tail.append(f"format=bgr24,subtitles=filename={ass_name}" + (f":fontsdir={fonts_dir}" if fonts_dir else ""))
    tail.append("scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int+bicubic,format=yuv420p,"
                "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv")
    graph += f";[{last}]{','.join(tail)}[vout]"
    args += ["-filter_complex", graph, "-map", "[vout]", "-c:v", "libx264", *FINAL_ENC.get(quality, FINAL_ENC["final"]),
             "-profile:v", "high", "-g", str(FPS * 2), "-r", str(FPS), "-movflags", "+faststart", str(out.resolve())]
    enc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(work))

    n = len(tl.shots)
    span = []
    for i, s in enumerate(tl.shots):
        pre, post = tl.handles(i)
        span.append((s.start - pre, s.end + post))
    live: dict[int, Prefetch] = {}
    ahead = 20
    cur: dict[int, np.ndarray] = {}
    card = card_img = None
    if outro:
        card = ff.FrameReader(Path(outro), ff.video_info(Path(outro)), W, H, 0.0, None, fps=FPS)
    try:
        for f in range(total):
            if card is not None and f >= tl.frames - outro_cross:
                got = card.read()
                card_img = got if got is not None else card_img
            if f >= tl.frames:                            # 엔딩 카드만 보이는 구간
                enc.stdin.write(np.ascontiguousarray(card_img).data)
                continue
            for i in range(n):
                if span[i][0] - ahead <= f < span[i][1] and i not in live and i not in cur:
                    if len(live) < 3:
                        live[i] = Prefetch(shot_frames(tl.shots[i], media[tl.shots[i].media], views[i], cv))
            act = [i for i in range(n) if span[i][0] <= f < span[i][1]]
            pics = []
            for i in act:
                if i not in live:
                    live[i] = Prefetch(shot_frames(tl.shots[i], media[tl.shots[i].media], views[i], cv))
                fr = live[i].get()
                if fr is None:                            # 원본이 모자라면 마지막 그림 유지
                    fr = cur.get(i)
                cur[i] = fr
                pics.append(fr)
            if len(pics) >= 2:
                s = tl.shots[act[-1]]
                img = transition(pics[-2], pics[-1], s.trans, f - span[act[-1]][0], max(1, s.trans_frames))
            else:
                img = pics[0]
            if card_img is not None:
                img = blend(img, card_img, _smooth((f - (tl.frames - outro_cross) + 0.5) / max(1, outro_cross)))
            if tl.fade_out > 0 and not outro:
                left = (total - f) / FPS
                if left < tl.fade_out:
                    img = cv2.convertScaleAbs(img, alpha=_smooth(max(0.0, left / tl.fade_out)))
            enc.stdin.write(np.ascontiguousarray(img).data)
            for i in [i for i in live if span[i][1] <= f + 1]:
                live.pop(i).close()
                cur.pop(i, None)
            if progress and f % 15 == 0:
                progress(f / total)
        enc.stdin.close()
        err = enc.stderr.read().decode("utf-8", "replace")
        if enc.wait() != 0:
            raise ff.FFmpegError(f"영상 인코딩 실패:\n{err[-1200:]}")
    except (BrokenPipeError, OSError) as e:
        err = enc.stderr.read().decode("utf-8", "replace") if enc.stderr else ""
        raise ff.FFmpegError(f"영상 인코딩이 중단됐습니다: {e}\n{err[-1200:]}") from e
    finally:
        for p in live.values():
            p.close()
        if card is not None:
            card.close()
        if enc.poll() is None:
            enc.kill()
            enc.wait()
        enc.stderr.close()
    return out
