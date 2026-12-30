"""말을 글자로 바꾸기 (faster-whisper).

두 가지 방식
  전체   : 방송 처음부터 끝까지 (정확하지만 오래 걸림)
  빠르게 : 소리·채팅·후원으로 먼저 후보를 고르고, 그 구간만 알아듣기
           3시간 방송이라도 실제로 알아듣는 건 30~40분 정도 → 저사양 PC 에서 몇 배 빠름

모델은 처음 한 번 인터넷에서 받아 data/models 에 둡니다 (small 기준 약 500MB).
그래픽카드로 못 돌리면 CPU 로 바꿔서 한 번 더 해봅니다 — 느려도 멈추지는 않게.
"""
from __future__ import annotations

import wave
from typing import Callable

import numpy as np

from .aspects import Cancelled, UnicutError, log
from .hardware import Profile, add_cuda_dlls
from .paths import MODEL_DIR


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
    mixed = (lang_mode == "auto")
    prompt = (
        "한국어와 현지어(베트남어, 영어)가 섞인 여행·일상 브이로그 대화입니다."
        if mixed else
        "한국어 인터넷 방송 대화입니다. 리액션, 웃음, 여행·일상·게임 용어, 별명을 자연스럽게 적습니다."
    )
    if hotwords:
        prompt += " 주요 단어: " + ", ".join(hotwords.split()[:25])
    opt = dict(
        language=None if mixed else "ko",
        vad_filter=True,                   # 말 없는 구간은 건너뜀 → 빠르고, 헛소리(환각)도 줄어듦
        vad_parameters={"min_silence_duration_ms": 450},
        word_timestamps=True,              # 단어마다 시각 → 자막을 말에 딱 맞춤
        condition_on_previous_text=False,  # 긴 방송에서 같은 문장이 반복되는 현상 방지
        beam_size=5 if profile.whisper_device == "cuda" else 3,  # CPU 최악 환경에서도 품질 우선
        initial_prompt=prompt,
    )
    if hotwords:
        opt["hotwords"] = hotwords         # 별명·고유명사를 미리 알려주면 덜 틀립니다
    return opt


def _run(model, audio, opt: dict):
    try:
        return model.transcribe(audio, **opt)
    except TypeError:
        opt = {k: v for k, v in opt.items() if k != "hotwords"}  # 오래된 faster-whisper
        return model.transcribe(audio, **opt)


def _collect(segments, offset: float, lo: float, hi: float, should_stop, on_seg) -> list[dict]:
    out = []
    for seg in segments:
        if should_stop():
            raise Cancelled()
        s, e = seg.start + offset, seg.end + offset
        on_seg(seg.end)
        if e < lo or s > hi:
            continue
        words = [{"start": round(w.start + offset, 2), "end": round(w.end + offset, 2), "word": w.word}
                 for w in (seg.words or [])]
        text = seg.text.strip()
        if text:
            out.append({"start": round(s, 2), "end": round(e, 2), "text": text, "words": words})
    return out


def transcribe(wav_path: str, duration: float, profile: Profile, on_progress: Callable[[float], None],
               should_stop: Callable[[], bool], model=None, hotwords: str = "", lang_mode: str = "ko") -> list[dict]:
    """방송 전체. [{start, end, text, words:[{start,end,word}]}]"""
    model = model or load_model(profile)
    segments, _info = _run(model, wav_path, _options(profile, hotwords, lang_mode=lang_mode))
    return _collect(segments, 0.0, 0.0, duration, should_stop, lambda t: on_progress(min(1.0, t / max(duration, 1))))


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
