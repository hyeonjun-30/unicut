"""말을 글자로 바꾸기 (faster-whisper).

두 가지 방식
  전체   : 방송 처음부터 끝까지 (정확하지만 오래 걸림)
  빠르게 : 소리·채팅·후원으로 먼저 후보를 고르고, 그 구간만 알아듣기
           3시간 방송이라도 실제로 알아듣는 건 30~40분 정도 → 저사양 PC 에서 몇 배 빠름

모델은 처음 한 번 인터넷에서 받아 data/models 에 둡니다 (small 기준 약 500MB).
그래픽카드로 못 돌리면 CPU 로 바꿔서 한 번 더 해봅니다 — 느려도 멈추지는 않게.
"""
from __future__ import annotations

import re
import wave
from typing import Callable

import numpy as np

from .aspects import Cancelled, UnicutError, log
from .hardware import Profile, add_cuda_dlls
from .paths import MODEL_DIR

# Whisper가 무음·길거리 소음에서 자주 뱉는 대표 환각 문구
_HALLUCINATION_PHRASES = (
    "구독과 좋아요",
    "구독 좋아요",
    "시청해 주셔서 감사합니다",
    "시청해주셔서 감사합니다",
    "영상이 유익하셨다면",
    "한글자막",
    "자막 제공",
    "MBC 뉴스",
    "KBS 뉴스",
    "SBS 뉴스",
    "아마라.org",
    "amara.org",
    "브이로그 대화입니다",
    "인터넷 방송 대화입니다",
)
_REPEAT_WORD_RE = re.compile(r"(\S{1,6})(?:\s+\1){2,}")
_REPEAT_CHAR_RE = re.compile(r"(.)\1{6,}")


def is_hallucination(text: str, no_speech_prob: float = 0.0,
                     avg_logprob: float = 0.0, compression_ratio: float = 1.0) -> bool:
    """음성 인식 결과 중 무음/소음 환각·반복 헛소리를 걸러냅니다."""
    t = (text or "").strip()
    if not t:
        return True
    # 1) 확률/압축률 지표 기반 차단
    if no_speech_prob >= 0.65 and avg_logprob < -0.5:
        return True
    if avg_logprob < -1.05:
        return True
    if compression_ratio > 2.2:
        return True
    # 2) 같은 짧은 단어 3회 이상 반복 ("앤옴? 앤옴? 앤옴?"), 같은 글자 7회 이상 반복
    if _REPEAT_WORD_RE.search(t) or _REPEAT_CHAR_RE.search(t):
        return True
    # 3) 유명 환각 상투어 (짧은 단독 문장일 때만)
    if len(t) <= 32 and any(p in t for p in _HALLUCINATION_PHRASES):
        return True
    return False


def load_model(profile: Profile):
    if profile.whisper_device == "cuda":
        add_cuda_dlls()
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise UnicutError("음성 인식 모듈(faster-whisper)이 설치되지 않았습니다.", "설치하기.bat 을 다시 실행해주세요.")

    tries = [(profile.whisper_device, profile.whisper_compute)]
    if profile.whisper_device != "cpu":
        tries.append(("cpu", "int8"))
    last = None
    for device, compute in tries:
        try:
            log.info("음성 인식 모델 불러오기: %s / %s / %s", profile.whisper_model, device, compute)
            return WhisperModel(profile.whisper_model, device=device, compute_type=compute,
                                download_root=str(MODEL_DIR), cpu_threads=max(1, (profile.cores or 2) - 1))
        except Exception as e:
            last = e
            log.info("모델 불러오기 실패 (%s): %s", device, e)
    msg = str(last)
    low = msg.lower()
    if any(k in low for k in ("huggingface", "connection", "resolve", "403", "forbidden", "proxy", "ssl",
                              "timed out", "httperror", "max retries")):
        raise UnicutError("음성 인식 모델을 받지 못했습니다.",
                          "처음 한 번은 인터넷에서 모델(huggingface.co)을 받아야 합니다. 인터넷 연결·회사 방화벽을 확인하고 '다시 하기' 를 눌러주세요."
                          " 당장 써야 하면 '다시 고르기' 에서 말 알아듣기를 '건너뛰기' 로 하세요.")
    raise UnicutError(f"음성 인식 모델을 불러오지 못했습니다: {msg}", "설정에서 모델을 한 단계 작은 것으로 바꿔 다시 해보세요.")


def _options(profile: Profile, hotwords: str, lang_mode: str = "ko") -> dict:
    # lang_mode == "auto": 한국어 + 외국어(베트남어·영어 등) 혼용 방송 — 언어 자동 감지
    # 주의: 설명 문장을 initial_prompt 로 넣으면 시끄러운 구간에서 그 문장이 그대로 자막 환각으로 튀어나옵니다.
    # 따라서 initial_prompt 는 쓰지 않고, 별명·고유명사만 hotwords 로 넘깁니다.
    mixed = (lang_mode == "auto")
    opt = dict(
        language=None if mixed else "ko",
        vad_filter=True,                   # 말 없는 구간은 건너뜀 → 빠르고, 헛소리(환각)도 줄어듦
        vad_parameters={"min_silence_duration_ms": 450},
        word_timestamps=True,              # 단어마다 시각 → 자막을 말에 딱 맞춤
        condition_on_previous_text=False,  # 긴 방송에서 같은 문장이 반복되는 현상 방지
        beam_size=5 if profile.whisper_device == "cuda" else 3,  # CPU 최악 환경에서도 품질 우선
        no_speech_threshold=0.6,
        log_prob_threshold=-0.8,
        compression_ratio_threshold=2.2,
        repetition_penalty=1.1,
        no_repeat_ngram_size=3,
    )
    if hotwords:
        opt["hotwords"] = hotwords         # 별명·고유명사를 미리 알려주면 덜 틀립니다
    return opt


def _run(model, audio, opt: dict):
    try:
        return model.transcribe(audio, **opt)
    except TypeError:
        # 구버전 faster-whisper 호환 폴백
        fallback_drop = {"hotwords", "repetition_penalty", "no_repeat_ngram_size"}
        opt2 = {k: v for k, v in opt.items() if k not in fallback_drop}
        return model.transcribe(audio, **opt2)


def _tidy_words(words: list[dict]) -> list[dict]:
    """문장 첫 단어가 앞쪽 정적까지, 끝 단어가 뒤쪽 정적까지 늘어지는 음성 인식 버릇을 다듬습니다."""
    if words and words[0]["end"] - words[0]["start"] > 1.2:
        words[0]["start"] = round(words[0]["end"] - 0.6, 2)
    if words and words[-1]["end"] - words[-1]["start"] > 1.5:
        words[-1]["end"] = round(words[-1]["start"] + 0.8, 2)
    return words


def _collect(segments, offset: float, lo: float, hi: float, should_stop, on_seg) -> list[dict]:
    out = []
    for seg in segments:
        if should_stop():
            raise Cancelled()
        s, e = seg.start + offset, seg.end + offset
        on_seg(seg.end)
        if e < lo or s > hi:
            continue
        text = seg.text.strip()
        if is_hallucination(
            text,
            no_speech_prob=float(getattr(seg, "no_speech_prob", 0.0) or 0.0),
            avg_logprob=float(getattr(seg, "avg_logprob", 0.0) or 0.0),
            compression_ratio=float(getattr(seg, "compression_ratio", 1.0) or 1.0),
        ):
            continue
        words = _tidy_words([{"start": round(w.start + offset, 2), "end": round(w.end + offset, 2), "word": w.word}
                             for w in (seg.words or [])])
        if words:
            s, e = words[0]["start"], words[-1]["end"]
        out.append({"start": round(s, 2), "end": round(e, 2), "text": text, "words": words})
    return out


def transcribe(wav_path: str, duration: float, profile: Profile, on_progress: Callable[[float], None],
               should_stop: Callable[[], bool], model=None, hotwords: str = "", lang_mode: str = "ko") -> list[dict]:
    """방송 전체. [{start, end, text, words:[{start,end,word}]}]"""
    # 파일 경로를 넘기면 새 PyAV 에서 'metadata_errors' 오류로 멈춥니다. 빠른 모드처럼 소리를 직접 읽어 10분씩 넘깁니다.
    model = model or load_model(profile)
    out: list[dict] = []
    a = 0.0
    while a < duration:
        b = min(duration, a + 600.0)
        audio = read_slice(wav_path, a, b)
        if len(audio) >= 1600:
            segments, _info = _run(model, audio, _options(profile, hotwords, lang_mode=lang_mode))
            out += _collect(segments, a, a, b, should_stop,
                            lambda t, a=a: on_progress(min(1.0, (a + t) / max(duration, 1))))
        a = b
    return out


def read_slice(wav_path: str, a: float, b: float) -> np.ndarray:
    """16kHz 모노 wav 에서 a~b 초만 읽어 float32 로 (모델이 바로 받는 형태)."""
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        w.setpos(min(int(a * sr), w.getnframes()))
        n = max(0, int((b - a) * sr))
        buf = w.readframes(n)
    return np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_windows(wav_path: str, windows: list[tuple[float, float]], profile: Profile,
                       on_progress: Callable[[float], None], should_stop: Callable[[], bool],
                       model=None, hotwords: str = "", lang_mode: str = "ko") -> list[dict]:
    """정해진 구간들만. 구간 앞뒤로 3초씩 더 듣고(문장이 잘리지 않게), 구간 밖 문장은 버립니다."""
    if not windows:
        return []
    model = model or load_model(profile)
    total = sum(b - a for a, b in windows) or 1
    done = 0.0
    out: list[dict] = []
    for a, b in windows:
        pad_a = max(0.0, a - 3)
        audio = read_slice(wav_path, pad_a, b + 3)
        if len(audio) < 1600:
            continue
        segments, _info = _run(model, audio, _options(profile, hotwords, lang_mode=lang_mode))
        base = done
        out += _collect(segments, pad_a, a, b, should_stop,
                        lambda t, base=base: on_progress(min(1.0, (base + min(t, b - a)) / total)))
        done += b - a
        on_progress(min(1.0, done / total))
    return out


# ---------- 구간 계산 ----------
def merge(windows: list[tuple[float, float]], gap: float = 2.0) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(round(a, 2), round(b, 2)) for a, b in out]


def subtract(windows: list[tuple[float, float]], covered: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """아직 알아듣지 않은 부분만 남깁니다 (다시 고르기 할 때 이미 한 구간은 다시 안 함)."""
    out = []
    for a, b in windows:
        pieces = [(a, b)]
        for ca, cb in covered:
            nxt = []
            for pa, pb in pieces:
                if cb <= pa or ca >= pb:
                    nxt.append((pa, pb))
                    continue
                if pa < ca:
                    nxt.append((pa, ca))
                if cb < pb:
                    nxt.append((cb, pb))
            pieces = nxt
        out += [(pa, pb) for pa, pb in pieces if pb - pa >= 2]
    return out
