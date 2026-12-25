"""단어 타이밍 맞추기: 노란 강조 자막이 실제 말과 맞도록.

edge-tts 는 단어 타이밍을 같이 주지만, 외부 음성(Higgsfield·ElevenLabs·직접 녹음)과 gTTS 는 없다.
  1) whisper: faster-whisper 가 설치돼 있으면 대본을 힌트(고유명사 사전 역할)로 받아쓰고,
     받아쓴 글자와 대본 글자를 맞춰 대본 단어마다 시작·끝 시각을 얻는다.
  2) energy: whisper 를 못 쓰면 소리 크기로 '말하는 구간'만 골라 그 안에 글자를 비례 배치한다.
     (예전처럼 전체 길이에 고르게 나누면 쉼 구간에서 자막이 앞서 나간다)

모델: 대본이 있는 음성 맞추기는 small(약 460MB), 말하는 영상 받아쓰기는 turbo(약 1.6GB, 더 정확)를 쓴다.
환경변수 REELS_WHISPER_MODEL 로 바꿀 수 있다. turbo 를 못 받으면 small 로 넘어간다.
처음 한 번 Hugging Face 에서 모델을 받는다 (huggingface.co 접속 필요).
"""

from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

import numpy as np

from .audio import decode, frame_db, speech_mask
from .subtitles import _WS, clean_text

Word = tuple[float, float, str]

_state: dict = {"models": {}, "failed": None}


def _norm(s: str) -> str:
    return re.sub(r"[^\w]", "", s).lower()


def _tokens(text: str) -> list[str]:
    return [t for t in _WS.split(clean_text(text)) if t]


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except Exception:
        return False
    return _state["failed"] is None


def _model(name: str, log=print):
    if name in _state["models"]:
        return _state["models"][name]
    # 회사망·클라우드처럼 허용 호스트가 정해진 곳에서도 받도록 Xet 가속 대신 일반 HTTPS 로 받는다
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from faster_whisper import WhisperModel

    log(f"받아쓰기 모델 불러오는 중… (Whisper {name}, 처음 한 번은 내려받기)")
    _state["models"][name] = WhisperModel(name, device="auto", compute_type="int8")
    return _state["models"][name]


def model_name(accurate: bool = False) -> str:
    return os.environ.get("REELS_WHISPER_MODEL") or ("turbo" if accurate else "small")


def transcribe(path: Path | np.ndarray, prompt: str = "", lang: str = "ko", accurate: bool = False, log=print, terms: str = "") -> list[dict]:
    """받아쓰기. [{"start","end","text","words":[(s,e,w)…]}] 문장(세그먼트) 단위. 실패하면 예외.

    path 자리에 16kHz 소리 배열을 바로 넣어도 된다. prompt 는 첫 30초에만, terms(이름·상품명)는 끝까지 힌트가 된다."""
    try:
        model = _model(model_name(accurate), log)
    except Exception as e:
        if not accurate or os.environ.get("REELS_WHISPER_MODEL"):
            raise
        log(f"⚠ 큰 받아쓰기 모델을 쓸 수 없어 작은 모델로 합니다 ({e.__class__.__name__})")
        model = _model("small", log)
    # 소리는 ffmpeg 로 직접 풀어서 넘긴다 (faster-whisper 내장 디코더는 PyAV 버전에 따라 깨질 수 있음)
    audio = path if isinstance(path, np.ndarray) else decode(path, 16000, 1)
    segments, _info = model.transcribe(
        audio, language=lang, word_timestamps=True, beam_size=5, vad_filter=False,
        condition_on_previous_text=False, initial_prompt=(prompt[:400] or None), hotwords=(terms[:400] or None))
    out = []
    for seg in segments:
        words = [(float(w.start), float(w.end), w.word.strip()) for w in (seg.words or []) if w.word.strip()]
        out.append({"start": float(seg.start), "end": float(seg.end), "text": seg.text.strip(), "words": words,
                    "logprob": round(float(seg.avg_logprob), 3), "no_speech": round(float(seg.no_speech_prob), 3)})
    return out


def whisper_words(path: Path, prompt: str = "", log=print) -> list[Word]:
    return [w for seg in transcribe(path, prompt, log=log) for w in seg["words"]]


def align_to_text(text: str, rec: list[Word], duration: float) -> list[Word]:
    """받아쓴 단어(rec)를 대본 단어에 맞춘다. 대본 글자의 30% 이상 맞지 않으면 [] (믿을 수 없음)."""
    tokens = _tokens(text)
    spans, pos = [], 0
    for t in tokens:
        n = len(_norm(t))
        spans.append((pos, pos + n))
        pos += n
    script = "".join(_norm(t) for t in tokens)
    if not script or not rec:
        return []
    chars, t0, t1 = [], [], []
    for s, e, w in rec:
        nw = _norm(w)
        for j, c in enumerate(nw):
            chars.append(c)
            t0.append(s + (e - s) * j / len(nw))
            t1.append(s + (e - s) * (j + 1) / len(nw))
    sm = difflib.SequenceMatcher(None, script, "".join(chars), autojunk=False)
    st = np.full(len(script), np.nan)
    en = np.full(len(script), np.nan)
    for a, b, size in sm.get_matching_blocks():
        st[a:a + size] = t0[b:b + size]
        en[a:a + size] = t1[b:b + size]
    known = np.flatnonzero(~np.isnan(st))
    if len(known) < max(2, 0.3 * len(script)):
        return []
    idx = np.arange(len(script))
    st = np.maximum.accumulate(np.interp(idx, known, st[known]))
    en = np.maximum(np.interp(idx, known, en[known]), st)
    words = []
    for tok, (a, b) in zip(tokens, spans):
        if b <= a:
            continue
        words.append((float(st[a]), float(min(duration, en[b - 1])), tok))
    return words


def energy_words(path: Path, text: str, hop: float = 0.01) -> list[Word]:
    """말하는 구간에만 글자를 비례 배치."""
    tokens = _tokens(text)
    lens = [len(_norm(t)) for t in tokens]
    total = sum(lens)
    if not tokens or total == 0:
        return []
    x = decode(path, 16000, 1)
    m = speech_mask(frame_db(x, 16000, hop), hop)
    voiced = np.flatnonzero(m)
    if len(voiced) < 5:
        return []
    words, pos = [], 0
    for tok, n in zip(tokens, lens):
        a = voiced[min(len(voiced) - 1, int(pos / total * len(voiced)))]
        b = voiced[min(len(voiced) - 1, max(0, int((pos + n) / total * len(voiced)) - 1))]
        words.append((a * hop, (b + 1) * hop, tok))
        pos += n
    return words


def align_speech(path: Path, text: str, duration: float, mode: str = "auto", prompt: str = "",
                 log=print) -> tuple[list[Word], str]:
    """(단어 타이밍, 쓴 방법). mode: auto | whisper | energy | off."""
    if mode == "off" or not path:
        return [], "off"
    if mode in ("auto", "whisper") and whisper_available():
        try:
            words = align_to_text(text, whisper_words(path, prompt or text, log), duration)
            if words:
                return words, "whisper"
            log("  Whisper 받아쓰기가 대본과 많이 달라 음성 구간 방식으로 맞춥니다.")
        except Exception as e:  # 모델 내려받기 실패 등 → 이번 실행에서는 다시 시도하지 않음
            _state["failed"] = f"{e.__class__.__name__}: {str(e)[:160]}"
            log(f"⚠ Whisper 를 쓸 수 없어 음성 구간 방식으로 맞춥니다 ({_state['failed']})")
    elif mode == "whisper" and _state["failed"] is None:
        log("⚠ faster-whisper 가 없어 음성 구간 방식으로 맞춥니다 (pip install faster-whisper).")
    return energy_words(path, text), "energy"
