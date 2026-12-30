"""무료 내장 효과음(SFX) 합성기 — 저작권 100% 자유 (numpy + wave 표준 라이브러리).

외부 음원 파일을 배포하지 않고, 쇼츠 훅·피크 줌인에 어울리는 깔끔한 짧은 효과음을
48kHz 스테레오 WAV 로 한 번만 생성해 data/sfx/ 에 캐시합니다.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .paths import DATA_DIR

SFX_DIR = DATA_DIR / "sfx"


def _write_stereo_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(samples, -1.0, 1.0)
    inter = np.repeat(pcm[:, None], 2, axis=1)
    data = (inter * 32767.0).astype(np.int16).tobytes()
    tmp = path.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)
    tmp.replace(path)
    return path


def ensure_pop_sfx() -> Path:
    """경쾌하고 부드러운 예능 팝/띵 효과음 (0.18초, 48kHz 스테레오)."""
    p = SFX_DIR / "pop.wav"
    if p.is_file() and p.stat().st_size > 1000:
        return p
    sr = 48000
    dur = 0.18
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    # 부드럽게 올라가는 팝(520Hz → 980Hz) + 맑은 배음(1480Hz)
    freq = 520.0 + 460.0 * (1.0 - np.exp(-t * 28.0))
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    env = np.minimum(1.0, t / 0.008) * np.exp(-t * 20.0)
    tone = 0.65 * np.sin(phase) + 0.35 * np.sin(2.0 * np.pi * 1480.0 * t) * np.exp(-t * 28.0)
    return _write_stereo_wav(p, (tone * env * 0.45).astype(np.float32), sr=sr)
