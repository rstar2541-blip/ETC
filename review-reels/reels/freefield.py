"""freefield 불러 쓰기: 내 그래픽카드로 도는 무료 AI 로 배경음악·효과음 만들기, 사진 선명하게 키우기, 누끼, 멈춘 사진에 카메라 움직임.

freefield(https://github.com/neuregex/freefield, MIT)는 공개 모델을 내 PC 에서 돌리는 스튜디오다.
install_freefield.bat 으로 설치하고 켜 두면 여기서 찾아 쓴다. 내 PC 에서 돌면 소재가 밖으로 나가지 않는다 (빌린 GPU 를 쓰면 그 서버로 간다).

  python -m reels.freefield status
  python -m reels.freefield music "warm acoustic, cozy kitchen" --seconds 32 -o bgm.wav
  python -m reels.freefield sound "butter sizzling in a pan" --seconds 6 -o sfx.wav
  python -m reels.freefield upscale 사진.jpg -o 선명.png --scale 2
  python -m reels.freefield cutout 제품.jpg -o 누끼.png
  python -m reels.freefield move 사진.jpg --camera in -o 움직임.mp4

같은 PC 에서 켜져 있으면 저절로 찾는다. 빌린 GPU(RunPod·Vast.ai)면 받은 주소(…/?key=…)를 환경변수 FREEFIELD_URL 에 넣는다.

MiniMax H3 로 도는 앱(h3-video·h3-photo·extend-video·reshoot)은 일부러 넣지 않았다. 모델 사용 허가가 한국을 제외한다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import ff
from .config import IMAGE_EXTS

LOCAL = {"127.0.0.1", "localhost", "::1"}
PORTS = range(3000, 3021)              # 설치 프로그램이 3000 부터 빈 곳에 띄운다
DONE = {"succeeded", "failed", "canceled", "expired", "lost"}


class FreefieldError(RuntimeError):
    """사용자에게 그대로 보여 줄 수 있는 문제."""


@dataclass(frozen=True)
class Tool:
    app: str                           # freefield 의 앱 이름
    label: str
    model: str                         # 만든 모델 (표시용)


TOOLS = {
    "music": Tool("music", "배경음악 만들기", "MiniMax-Music3"),
    "sound": Tool("sfx", "효과음 만들기", "Stable Audio 3"),
    "upscale": Tool("upscale", "사진 선명하게 키우기", "SeedVR2"),
    "cutout": Tool("remove-bg", "누끼 (배경 지우기)", "BiRefNet"),
    "move": Tool("camera-moves", "멈춘 사진에 카메라 움직임", "Wan 2.2 Fun Camera"),
}
CAMERA = {"in": "Zoom In", "out": "Zoom Out", "left": "Pan Left", "right": "Pan Right", "up": "Pan Up", "down": "Pan Down"}
# 사진 속 물건이 바뀌지 않게 하는 설명 (움직이는 것은 카메라뿐)
STILL = ("Static scene. Only the camera moves, slowly and smoothly. The subject, its shape, size, color, texture, label and text "
         "stay exactly as in the photo. No people, no hands, no added objects, natural light.")
SIZES = (480, 640, 720, 832, 960)      # camera-moves 가 받는 가로·세로
RANK = {"fits": 0, "offload": 1, "no": 2}   # freefield 가 카드 크기별로 재어 둔 결과: 들어감 · RAM 을 함께 씀 · 메모리 부족으로 실패


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None


class Freefield:
    """켜져 있는 freefield 하나."""

    def __init__(self, url: str, key: str = "", timeout: float = 30.0):
        u = urllib.parse.urlsplit(url if "://" in url else f"http://{url}")
        if u.scheme not in ("http", "https") or not u.hostname:
            raise FreefieldError(f"freefield 주소가 올바르지 않습니다: {url}")
        self.local = u.hostname in LOCAL
        if u.scheme == "http" and not self.local:
            raise FreefieldError("빌린 GPU 는 https 로 시작하는 주소를 쓰세요 (암호와 사진이 그대로 보이는 http 주소는 쓰지 않습니다).")
        self.base = f"{u.scheme}://{u.netloc}"
        self.key = key or urllib.parse.parse_qs(u.query).get("key", [""])[0]
        self.timeout = timeout
        self._cookies: dict[str, str] = {}
        self._device: dict | None = None
        handlers: list = [_NoRedirect()] + ([urllib.request.ProxyHandler({})] if self.local else [])
        self._http = urllib.request.build_opener(*handlers)
        self._apps: dict[str, dict] | None = None

    # ------------------------------------------------------------ 주고받기
    def _open(self, path: str, data: bytes | None = None, headers: dict | None = None, timeout: float | None = None):
        if not path.startswith("/") or path.startswith("//"):   # 다른 서버로 암호나 사진이 가지 않게
            raise FreefieldError("freefield 가 알 수 없는 주소를 돌려주어 멈췄습니다.")
        h = {"User-Agent": "review-reels", **(headers or {})}
        if self._cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        try:
            r = self._http.open(urllib.request.Request(self.base + path, data=data, headers=h), timeout=timeout or self.timeout)
        except urllib.error.HTTPError as e:
            r = e                                          # 303(로그인)·401·400 도 내용을 읽어야 한다
        except (urllib.error.URLError, OSError) as e:
            raise FreefieldError(f"freefield 에 연결하지 못했습니다 ({self.base}): {getattr(e, 'reason', e)}") from e
        for c in r.headers.get_all("Set-Cookie") or []:
            name, _, value = c.split(";", 1)[0].partition("=")
            self._cookies[name.strip()] = value.strip()
        return r

    def login(self) -> None:
        """암호(?key=…)를 쿠키로 바꾼다. 암호가 없는 freefield 면 아무 일도 하지 않는다."""
        if self.key and "ff_key" not in self._cookies:
            with self._open("/?" + urllib.parse.urlencode({"key": self.key})):
                pass

    def json(self, path: str, data: bytes | None = None, headers: dict | None = None, timeout: float | None = None) -> dict:
        self.login()
        with self._open(path, data, headers, timeout) as r:
            body = r.read()
            try:
                d = json.loads(body)
            except ValueError:
                d = {"error": body[:200].decode("utf-8", "replace")}
            if r.status == 401:
                raise FreefieldError("freefield 암호가 맞지 않습니다. 시작할 때 나온 주소(…/?key=…)를 FREEFIELD_URL 에 넣어 주세요.")
            if r.status >= 400:
                raise FreefieldError(f"freefield: {d.get('error') or r.status}")
            return d

    # ------------------------------------------------------------ 무엇을 쓸 수 있나
    def apps(self) -> dict[str, dict]:
        if self._apps is None:
            self._apps = {a["id"]: a for a in self.json("/api/apps")["apps"]}
        return self._apps

    def device(self) -> dict:
        if self._device is None:
            self._device = self.json("/api/gpu?device=1").get("device") or {}
        return self._device

    def _fit(self, app: dict, version: str) -> str:
        """이 카드에서 그 버전이 도는지 (freefield 가 재어 둔 표)."""
        gb = self.device().get("vram_total_gb") or 0
        tiers = (app.get("vram") or {}).get("tiers") or {}
        size = max((s for s in map(int, tiers) if s <= gb + 1), default=min(map(int, tiers), default=0))
        return (tiers.get(str(size)) or {}).get(version, "fits") if gb else "fits"

    def ready(self, tool: str) -> tuple[str | None, str]:
        """(쓸 버전 full | lite | None, 쓸 수 없으면 그 이유)."""
        a = self.apps().get(TOOLS[tool].app)
        if a is None or not a.get("runnable"):
            return None, "이 freefield 에는 없는 기능입니다"
        need, lite = a.get("needs"), a.get("lite")
        have = ([] if need else ["full"]) + (["lite"] if lite and not lite.get("needs") else [])
        if have:                                           # 받아 둔 것 가운데 이 카드에 맞는 쪽 (같으면 전체 버전)
            best = min(have, key=lambda v: RANK.get(self._fit(a, v), 0))
            if self._fit(a, best) != "no":
                return best, ""
            pack = f" 작은 카드용 '{lite['pack']}' 묶음을 받으면 됩니다" if lite else ""
            return None, f"이 그래픽카드({self.device().get('vram_total_gb')}GB)에서는 메모리가 모자랍니다.{pack}"
        waiting = next((n for n in (need, (lite or {}).get("needs")) if n and n.get("kind") == "downloading"), None)
        if waiting:
            return None, "모델을 받는 중입니다. 다 받으면 바로 쓸 수 있어요"
        if need["kind"] in ("token", "license"):
            return None, f"Hugging Face 에서 사용 조건에 동의해야 합니다: {', '.join(need.get('repos') or [])}"
        if need["kind"] == "failed":
            return None, f"모델을 받지 못했습니다 ({need.get('error') or '이유 모름'}). freefield 화면의 Models 에서 다시 받으세요"
        if lite and RANK.get(self._fit(a, "lite"), 0) < RANK.get(self._fit(a, "full"), 0):
            need = lite["needs"]                           # 이 카드에는 작은 버전이 맞다
        gb = f" ({need['gb']:.0f}GB)" if need.get("gb") else ""
        return None, f"모델이 없습니다. freefield 화면의 Models 에서 '{need.get('pack')}' 묶음을 받으세요{gb}"

    # ------------------------------------------------------------ 만들기
    def run(self, tool: str, values: dict | None = None, files: dict[str, Path] | None = None, log=print, wait: float = 3600.0) -> list[tuple[str, bytes]]:
        """기능 하나를 돌려 [(파일 이름, 내용)] 을 받는다."""
        t = TOOLS[tool]
        version, why = self.ready(tool)
        if version is None:
            raise FreefieldError(f"{t.label}: {why}.")
        mark = uuid.uuid4().hex
        body = bytearray()
        for k, v in (values or {}).items():
            v = str(v).lower() if isinstance(v, bool) else str(v)
            body += f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, p in (files or {}).items():                 # 파일 이름은 보내지 않는다 (이름에 개인정보가 있을 수 있음)
            body += f'--{mark}\r\nContent-Disposition: form-data; name="{k}"; filename="input{Path(p).suffix.lower()}"\r\n' \
                    f'Content-Type: application/octet-stream\r\n\r\n'.encode() + Path(p).read_bytes() + b"\r\n"
        body += f"--{mark}--\r\n".encode()
        if files and not self.local:
            log(f"⚠ 사진을 빌린 서버({urllib.parse.urlsplit(self.base).hostname})로 보냅니다.")
        log(f"{t.label} 시작 (모델 {t.model}{' · 작은 카드용' if version == 'lite' else ''})")
        d = self.json(f"/api/apps/{t.app}/run?variant={version}", bytes(body), {"Content-Type": f"multipart/form-data; boundary={mark}"}, 300)
        t0, said = time.time(), -1
        while d["status"] not in DONE:
            if time.time() - t0 > wait:
                self._open(f"/api/history/{d['id']}/cancel", b"").close()
                raise FreefieldError(f"{t.label}: {wait / 60:.0f}분이 지나도 끝나지 않아 멈췄습니다.")
            time.sleep(1.0 if time.time() - t0 < 30 else 3.0)
            d = self.json(f"/api/history/{d['id']}")
            pct = int(((d.get("progress") or {}).get("value") or 0) * 100)
            if pct >= said + 20:
                said = pct
                log(f"  만드는 중… {pct}%")
        if d["status"] != "succeeded":
            raise FreefieldError(f"{t.label}: 만들지 못했습니다 ({(d.get('error') or {}).get('message') or d['status']})")
        out = []
        for o in d["outputs"]:
            with self._open(o["url"], timeout=300) as r:
                if r.status != 200:
                    raise FreefieldError(f"{t.label}: 결과 파일을 받지 못했습니다 ({r.status})")
                out.append((o["file"], r.read()))
        if not out:
            raise FreefieldError(f"{t.label}: 결과 파일이 없습니다.")
        log(f"  {time.time() - t0:.0f}초 걸렸습니다")
        return out


# ---------------------------------------------------------------- 찾기

def _docker_key() -> str:
    """설치 프로그램으로 켠 freefield 의 암호 (도커 기록의 '…/?key=…')."""
    exe = shutil.which("docker") or next((p for p in [os.path.join(os.environ.get("ProgramFiles", ""), r"Docker\Docker\resources\bin\docker.exe")]
                                          if os.path.isfile(p)), None)
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "logs", "freefield"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    keys = re.findall(rb"[?&]key=([\w.~-]+)", r.stdout + r.stderr)
    return keys[-1].decode() if keys else ""


def find(url: str = "", log=print) -> Freefield:
    """켜져 있는 freefield 를 찾아 로그인한다. 없으면 어떻게 하면 되는지 알려 준다."""
    given = url or os.environ.get("FREEFIELD_URL", "")
    if given:
        f = Freefield(given, os.environ.get("FREEFIELD_KEY", ""))
        f.apps()
        return f
    def listening(port: int) -> int | None:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.5):
                return port
        except OSError:
            return None

    for port in filter(None, ff.parallel(listening, list(PORTS), workers=len(PORTS))):
        f = Freefield(f"http://127.0.0.1:{port}", timeout=5)
        try:
            with f._open("/api/gpu") as r:
                d = json.loads(r.read())
        except (FreefieldError, ValueError):
            continue                                       # 아무것도 없거나 다른 프로그램
        if not isinstance(d, dict) or not ("always_on" in d or "passcode" in str(d.get("error"))):
            continue
        f.timeout = 30.0
        if r.status == 401:
            f.key = os.environ.get("FREEFIELD_KEY", "") or _docker_key()
            if not f.key:
                raise FreefieldError("freefield 는 켜져 있지만 암호를 찾지 못했습니다. 브라우저에 열린 주소(…/?key=…)를 FREEFIELD_URL 에 넣어 주세요.")
        f.apps()
        return f
    raise FreefieldError("켜져 있는 freefield 를 찾지 못했습니다. 바탕화면의 Freefield 를 켜거나, 처음이면 review-reels 폴더의 install_freefield.bat 을 "
                         "실행하세요. 빌린 GPU 면 받은 주소를 FREEFIELD_URL 에 넣으세요.")


# ---------------------------------------------------------------- 쓰기 쉬운 모양

def _photo(path: Path) -> Path:
    p = Path(path)
    if not p.exists():
        raise FreefieldError(f"파일이 없습니다: {p}")
    if p.suffix.lower() not in IMAGE_EXTS:
        raise FreefieldError(f"사진 파일이 아닙니다: {p.name}")
    return p


def _upright(path: Path, work: Path) -> Path:
    """휴대폰 사진의 회전을 바로잡고 위치정보를 뺀 PNG (HEIC 도 여기서 바뀐다)."""
    from .media import load_photo

    out = work / "input.png"
    load_photo(path).save(out)
    return out


def _save(name: str, data: bytes, out: Path) -> Path:
    """받은 파일을 원하는 형식으로 저장한다."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if Path(name).suffix.lower() == out.suffix.lower():
        out.write_bytes(data)
        return out
    raw = out.with_name(out.stem + "_raw" + Path(name).suffix)
    raw.write_bytes(data)
    try:
        if out.suffix.lower() in IMAGE_EXTS:
            from PIL import Image

            with Image.open(raw) as im:
                (im.convert("RGB") if out.suffix.lower() in (".jpg", ".jpeg") else im).save(out, quality=95)
        else:
            ff.run(["-i", str(raw), str(out)])
    finally:
        raw.unlink(missing_ok=True)
    return out


def best_size(w: int, h: int, most: float = 0.70e6) -> tuple[int, int]:
    """사진과 비율이 가장 비슷하고 되도록 큰 영상 크기."""
    want = w / h
    pairs = [(a, b) for a in SIZES for b in SIZES if a * b <= most]
    return min(pairs, key=lambda p: (round(abs(p[0] / p[1] / want - 1), 2), -p[0] * p[1]))


def make(tool: str, out: Path, *, text: str = "", photo: Path | None = None, seconds: float = 30, scale: int = 2, camera: str = "in",
         seed: int = -1, f: Freefield | None = None, log=print) -> Path:
    """tool = music | sound | upscale | cutout | move. 결과 파일 경로를 돌려준다."""
    import tempfile

    out = Path(out)
    if tool in ("music", "sound") and not text.strip():
        raise FreefieldError("어떤 소리를 만들지 설명을 적어 주세요 (영어가 가장 정확합니다).")
    if tool == "cutout" and out.suffix.lower() in (".jpg", ".jpeg"):
        raise FreefieldError("누끼는 투명한 배경을 담을 수 있는 .png 로 저장하세요.")
    src = _photo(photo) if tool in ("upscale", "cutout", "move") else None
    f = f or find(log=log)
    with tempfile.TemporaryDirectory(prefix="freefield_") as tmp:
        files = {"image": _upright(src, Path(tmp))} if src else {}
        if tool == "music":
            values = {"style": text, "lyrics": "", "seconds": int(min(240, max(10, round(seconds)))), "seed": seed}
        elif tool == "sound":
            values = {"description": text, "category": "SFX", "seconds": int(min(180, max(1, round(seconds)))), "seed": seed}
        elif tool == "upscale":
            values = {"scale": scale, "seed": seed}
        elif tool == "cutout":
            values = {}
        else:
            from PIL import Image

            with Image.open(files["image"]) as im:
                w, h = best_size(*im.size)
            values = {"prompt": f"{text.strip()} {STILL}".strip(), "camera": CAMERA[camera], "speed": 0.6, "width": w, "height": h, "frames": 81, "seed": seed}
        got = f.run(tool, values, files, log)
    done = _save(*got[0], out)
    log(f"✅ {done}")
    if tool == "music":
        log("   인스타에 올릴 때 AI 로 만든 음악이라고 표시하세요 (음악 모델의 사용 조건).")
    elif tool == "upscale":
        log("   ⚠ 원본에 없던 질감이나 글자가 생길 수 있어요. 원본과 나란히 보고, 제품이 달라 보이면 원본을 쓰세요.")
    elif tool == "move":
        log("   물건의 모양과 글자가 바뀌지 않았는지 처음·가운데·끝을 확인하세요. 바뀌었으면 쓰지 마세요.")
    return done


def status(f: Freefield, log=print) -> bool:
    d = f.device()
    card = f" · {d['name']} {d.get('vram_total_gb') or '?'}GB" if d.get("name") else ""
    log(f"freefield 켜져 있음 ({f.base}){card}")
    for k, t in TOOLS.items():
        version, why = f.ready(k)
        log(f"  {'✔' if version else '✕'} {k:8s} {t.label}" + (" (작은 카드용)" if version == "lite" else "") + (f" — {why}" if why else f"  [{t.model}]"))
    return any(f.ready(k)[0] for k in TOOLS)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="내 그래픽카드로 도는 무료 AI(freefield) 불러 쓰기")
    ap.add_argument("--url", default="", help="freefield 주소 (같은 PC 면 필요 없음)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="켜져 있는지, 쓸 수 있는 기능")
    for k in ("music", "sound"):
        p = sub.add_parser(k, help=TOOLS[k].label)
        p.add_argument("text", help="어떤 소리인지 (영어가 가장 정확함)")
        p.add_argument("--seconds", type=float, default=30 if k == "music" else 6)
    for k in ("upscale", "cutout", "move"):
        p = sub.add_parser(k, help=TOOLS[k].label)
        p.add_argument("photo", type=Path)
        if k == "upscale":
            p.add_argument("--scale", type=int, default=2, choices=[2, 4])
        if k == "move":
            p.add_argument("--camera", default="in", choices=list(CAMERA), help="다가가기 · 물러나기 · 왼쪽 · 오른쪽 · 위 · 아래")
            p.add_argument("--text", default="", help="사진 설명 (선택, 영어)")
    for k, p in sub.choices.items():
        if k != "status":
            p.add_argument("-o", "--out", type=Path, required=True)
            if k != "cutout":
                p.add_argument("--seed", type=int, default=-1, help="같은 숫자면 같은 결과")
    a = ap.parse_args(argv)
    try:
        f = find(a.url)
        if a.cmd == "status":
            return 0 if status(f) else 1
        make(a.cmd, a.out, f=f, **{k: getattr(a, k) for k in ("text", "photo", "seconds", "scale", "camera", "seed") if hasattr(a, k)})
        return 0
    except FreefieldError as e:
        print(f"✕ {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
