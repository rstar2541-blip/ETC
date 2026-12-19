"""AI 음성 (TTS).

기본: edge-tts (Microsoft 신경망 음성, 무료, API 키 불필요, 인터넷 필요)
      → 단어별 타이밍까지 받아서 자막을 음성에 정확히 맞춤
대체: gTTS (설치되어 있으면) → 그래도 안 되면 무음 + 글자 수 기반 타이밍
외부: voice_dir 에 장면별 음성 파일(01.mp3, 02.wav …)이 있으면 그것을 우선 사용
      (Higgsfield TTS·보이스 클론, ElevenLabs, 직접 녹음 + Adobe 음성 보정 등)
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import ff


@dataclass
class Speech:
    text: str
    path: Path | None
    duration: float
    words: list[tuple[float, float, str]] = field(default_factory=list)  # (시작, 끝, 텍스트)
    engine: str = "none"


def _estimate_duration(text: str, rate: int) -> float:
    chars = len(re.sub(r"\s+", "", text))
    base = chars / 6.8 + 0.25 * len(re.findall(r"[.!?,]", text))
    return max(0.9, base / (1 + rate / 100.0))


def _edge_rate(rate: int) -> str:
    return f"{'+' if rate >= 0 else ''}{int(rate)}%"


def _edge_network() -> dict:
    """회사망·클라우드처럼 프록시를 거쳐야 하는 환경 대응.

    edge-tts 는 wss:// 로 접속하는데 aiohttp 는 wss 에 HTTPS_PROXY 를 자동 적용하지 않으므로 직접 넘기고,
    프록시가 TLS 를 다시 맺는 경우를 위해 SSL_CERT_FILE 의 인증서 묶음을 신뢰하게 한다.
    """
    import os
    import ssl

    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    cafile = os.environ.get("SSL_CERT_FILE")
    if cafile and os.path.exists(cafile):
        try:
            import edge_tts.communicate as ec

            ec.SSL_CTX = ssl.create_default_context(cafile=cafile)
        except Exception:
            pass
    return {"proxy": proxy} if proxy else {}


async def _edge_one(text: str, voice: str, rate: int, out: Path) -> list[tuple[float, float, str]]:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=_edge_rate(rate), boundary="WordBoundary", **_edge_network())
    words = []
    with open(out, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                s = chunk["offset"] / 1e7
                words.append((s, s + chunk["duration"] / 1e7, chunk["text"]))
    if out.stat().st_size == 0:
        raise RuntimeError("edge-tts 가 빈 오디오를 반환했습니다.")
    return words


async def _edge_many(items, voice, rate):
    sem = asyncio.Semaphore(4)

    async def one(text, out):
        async with sem:
            return await _edge_one(text, voice, rate, out)

    return await asyncio.gather(*(one(t, o) for t, o in items), return_exceptions=True)


def _gtts(text: str, out: Path, rate: int) -> None:
    from gtts import gTTS

    raw = out.with_suffix(".raw.mp3")
    gTTS(text, lang="ko").save(str(raw))
    tempo = max(0.5, min(2.0, 1.0 + rate / 100.0 + 0.1))  # gTTS 는 기본 속도가 느린 편
    ff.run(["-i", str(raw), "-filter:a", f"atempo={tempo:.3f}", str(out)])
    raw.unlink(missing_ok=True)


AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac"}


def find_voice_files(voice_dir: Path | None, n: int) -> dict[int, Path]:
    """외부 음성 파일 찾기. 파일 이름의 첫 숫자 = 장면 번호(1부터). 예: 01.mp3, scene_2.wav"""
    found: dict[int, Path] = {}
    if not voice_dir or not Path(voice_dir).is_dir():
        return found
    for p in sorted(Path(voice_dir).iterdir()):
        m = re.search(r"\d+", p.stem)
        if p.suffix.lower() in AUDIO_EXTS and m:
            k = int(m.group()) - 1
            if 0 <= k < n and k not in found:
                found[k] = p
    return found


def _prep_external(src: Path, out: Path, clean: str = "auto", log=print) -> float:
    """외부 음성(Higgsfield·ElevenLabs·직접 녹음 등) 정리: 잡음 제거(잡음이 있을 때) → 앞뒤 무음 자르기
    → 문장 중간 0.3초 넘는 쉼 줄이기 → 장면끼리 음량 맞추기(-16 LUFS). clean="off" 면 앞뒤 무음만 자른다."""
    from .audio import clean_voice

    r = clean_voice(src, out, clean, log=log)
    notes = []
    if r["denoised"]:
        notes.append(f"잡음 제거(바닥 {r['noise_floor']}dB)")
    if r["shortened"] >= 0.05:
        notes.append(f"긴 쉼 {r['shortened']:.1f}초 줄임")
    if abs(r["gain"]) >= 0.5:
        notes.append(f"음량 {r['gain']:+.1f}dB")
    if notes:
        log(f"  {src.name}: {' · '.join(notes)}")
    return r["duration"]


def synthesize_all(texts: list[str], out_dir: Path, voice: str, rate: int, engine: str = "auto",
                   log=print, voice_dir: Path | None = None, voice_clean: str = "auto") -> list[Speech]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Speech | None] = [None] * len(texts)
    targets = [(i, t.strip()) for i, t in enumerate(texts)]
    for i, t in targets:
        if not t:
            results[i] = Speech(t, None, 0.6, [], "none")

    external = find_voice_files(voice_dir, len(texts))
    for i, src in external.items():
        if results[i] is not None:
            continue
        o = out_dir / f"voice_{i:02d}_ext.wav"
        try:
            results[i] = Speech(targets[i][1], o, _prep_external(src, o, voice_clean, log), [], "file")
        except Exception as e:
            log(f"음성 파일을 읽지 못함({src.name}): {str(e)[:120]}")
    if external:
        used = sum(1 for r in results if r and r.engine == "file")
        log(f"외부 음성 파일 {used}개 사용 (나머지 {len(texts) - used}개 장면은 {engine} 엔진)")

    pending = [(i, t) for i, t in targets if results[i] is None]

    if engine in ("auto", "edge") and pending:
        try:
            outs = [out_dir / f"voice_{i:02d}.mp3" for i, _ in pending]
            got = asyncio.run(_edge_many([(t, o) for (_, t), o in zip(pending, outs)], voice, rate))
            failed, errors = [], []
            for (i, t), o, res in zip(pending, outs, got):
                if isinstance(res, BaseException):
                    failed.append((i, t))
                    errors.append(res)
                else:
                    results[i] = Speech(t, o, ff.duration_of(o), res, "edge")
            if errors:
                e = errors[0]
                log(f"edge-tts 실패 {len(errors)}건 ({e.__class__.__name__}: {str(e)[:120]})")
            pending = failed
        except ImportError:
            log("edge-tts 가 설치되어 있지 않습니다 (pip install edge-tts).")
        except Exception as e:
            log(f"edge-tts 사용 불가: {e.__class__.__name__}: {str(e)[:160]}")

    if engine in ("auto", "gtts") and pending:
        try:
            import gtts  # noqa: F401
        except ImportError:
            if engine == "gtts":
                log("gTTS 가 설치되어 있지 않습니다 (pip install gTTS).")
        else:
            still = []
            for i, t in pending:
                o = out_dir / f"voice_{i:02d}.mp3"
                try:
                    _gtts(t, o, rate)
                    results[i] = Speech(t, o, ff.duration_of(o), [], "gtts")
                except Exception as e:
                    log(f"gTTS 실패: {e.__class__.__name__}")
                    still.append((i, t))
            pending = still

    if pending:
        if engine != "none":
            log("⚠ AI 음성을 만들지 못해 해당 장면은 무음(자막만)으로 만듭니다. 인터넷 연결을 확인해 주세요.")
        for i, t in pending:
            results[i] = Speech(t, None, _estimate_duration(t, rate), [], "none")

    return [r for r in results if r is not None]
