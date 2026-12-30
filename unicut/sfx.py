"""무료 내장 효과음(SFX 10종) · 무료 배경음(BGM 4종) 합성기 — 저작권 100% 자유.

외부 저작권 음원을 배포하지 않고, numpy + wave 표준 라이브러리만으로
48kHz 스테레오 WAV 를 data/sfx/ 및 data/bgm/ 에 한 번만 생성해 캐시합니다.
상업적 유튜브 수익 창출에 저작권 문제가 전혀 없습니다 (자체 합성 CC0).
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .paths import DATA_DIR

SFX_DIR = DATA_DIR / "sfx"
BGM_DIR = DATA_DIR / "bgm"
SR = 48000

SFX_CATALOG = [
    {"id": "pop", "name": "팝 (경쾌한 등장)", "license": "CC0 · 자체 합성"},
    {"id": "ding", "name": "띵 (정답 · 포인트)", "license": "CC0 · 자체 합성"},
    {"id": "boing", "name": "띠용 (당황 · 코믹)", "license": "CC0 · 자체 합성"},
    {"id": "boom", "name": "쿵 (충격 · 반전)", "license": "CC0 · 자체 합성"},
    {"id": "whoosh", "name": "쉭 (화면 전환 · 줌인)", "license": "CC0 · 자체 합성"},
    {"id": "chime", "name": "딩동댕 (축하 · 후원)", "license": "CC0 · 자체 합성"},
    {"id": "camera", "name": "찰칵 (스냅 · 강조)", "license": "CC0 · 자체 합성"},
    {"id": "riser", "name": "두구두구 (긴장 고조)", "license": "CC0 · 자체 합성"},
    {"id": "fail", "name": "삐익 (실패 · 망함)", "license": "CC0 · 자체 합성"},
    {"id": "sparkle", "name": "반짝 (설렘 · 감동)", "license": "CC0 · 자체 합성"},
]

BGM_CATALOG = [
    {"id": "lofi_warm", "name": "따뜻한 브이로그 로파이", "mood": "여행 · 일상", "license": "CC0 · 자체 합성"},
    {"id": "upbeat_variety", "name": "경쾌한 예능 리듬", "mood": "예능 · 티키타카", "license": "CC0 · 자체 합성"},
    {"id": "night_chill", "name": "밤거리 감성 신스", "mood": "야방 · 커플", "license": "CC0 · 자체 합성"},
    {"id": "tension_pulse", "name": "긴장감 펄스 비트", "mood": "반전 · 게임", "license": "CC0 · 자체 합성"},
]


def _write_stereo_wav(path: Path, samples: np.ndarray, sr: int = SR) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(samples, -1.0, 1.0)
    inter = np.repeat(pcm[:, None], 2, axis=1) if pcm.ndim == 1 else pcm
    data = (inter * 32767.0).astype(np.int16).tobytes()
    tmp = path.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)
    tmp.replace(path)
    return path


def _synth_sfx(sfx_id: str) -> np.ndarray:
    rng = np.random.default_rng(42)
    if sfx_id == "ding":
        t = np.linspace(0, 0.45, int(SR * 0.45), endpoint=False, dtype=np.float32)
        env = np.minimum(1.0, t / 0.005) * np.exp(-t * 8.5)
        sig = 0.6 * np.sin(2 * np.pi * 1046.5 * t) + 0.3 * np.sin(2 * np.pi * 2093.0 * t) + 0.1 * np.sin(2 * np.pi * 3136.0 * t)
        return (sig * env * 0.5).astype(np.float32)
    if sfx_id == "boing":
        t = np.linspace(0, 0.38, int(SR * 0.38), endpoint=False, dtype=np.float32)
        freq = 220.0 + 340.0 * (1.0 - np.exp(-t * 10.0)) + 45.0 * np.sin(2 * np.pi * 22.0 * t)
        phase = 2 * np.pi * np.cumsum(freq) / SR
        env = np.minimum(1.0, t / 0.01) * np.exp(-t * 6.0)
        return (np.sin(phase) * env * 0.55).astype(np.float32)
    if sfx_id == "boom":
        t = np.linspace(0, 0.55, int(SR * 0.55), endpoint=False, dtype=np.float32)
        freq = 135.0 * np.exp(-t * 9.0) + 42.0
        phase = 2 * np.pi * np.cumsum(freq) / SR
        sub = np.sin(phase) * np.exp(-t * 5.0)
        hit = rng.standard_normal(len(t)).astype(np.float32) * np.exp(-t * 35.0) * 0.35
        return np.tanh((sub * 0.9 + hit) * 1.3).astype(np.float32) * 0.65
    if sfx_id == "whoosh":
        t = np.linspace(0, 0.28, int(SR * 0.28), endpoint=False, dtype=np.float32)
        noise = rng.standard_normal(len(t)).astype(np.float32)
        # 간단한 이동 평균 저역 통과 + 벨 엔벨로프
        k = np.ones(18, dtype=np.float32) / 18.0
        smooth = np.convolve(noise, k, mode="same")
        env = np.sin(np.pi * t / 0.28) ** 1.6
        return (smooth * env * 0.85).astype(np.float32)
    if sfx_id == "chime":
        t = np.linspace(0, 0.60, int(SR * 0.60), endpoint=False, dtype=np.float32)
        sig = np.zeros_like(t)
        for idx, f in enumerate((523.25, 659.25, 783.99, 1046.5)):
            t0 = idx * 0.08
            m = t >= t0
            dt = t[m] - t0
            sig[m] += np.sin(2 * np.pi * f * dt) * np.minimum(1.0, dt / 0.006) * np.exp(-dt * 9.0) * 0.35
        return sig.astype(np.float32)
    if sfx_id == "camera":
        t = np.linspace(0, 0.14, int(SR * 0.14), endpoint=False, dtype=np.float32)
        n1 = rng.standard_normal(len(t)).astype(np.float32)
        env = np.exp(-((t - 0.015) / 0.008) ** 2) + 0.7 * np.exp(-((t - 0.065) / 0.012) ** 2)
        return (n1 * env * 0.55).astype(np.float32)
    if sfx_id == "riser":
        t = np.linspace(0, 0.70, int(SR * 0.70), endpoint=False, dtype=np.float32)
        freq = 180.0 + 720.0 * (t / 0.70) ** 2
        phase = 2 * np.pi * np.cumsum(freq) / SR
        pulse = 0.5 + 0.5 * np.sin(2 * np.pi * (8.0 + 18.0 * t) * t)
        env = (t / 0.70) ** 1.3 * np.minimum(1.0, (0.70 - t) / 0.04)
        return (np.sin(phase) * pulse * env * 0.45).astype(np.float32)
    if sfx_id == "fail":
        t = np.linspace(0, 0.48, int(SR * 0.48), endpoint=False, dtype=np.float32)
        freq = np.where(t < 0.22, 310.0, 210.0 - 70.0 * (t - 0.22))
        phase = 2 * np.pi * np.cumsum(freq) / SR
        env = np.minimum(1.0, t / 0.01) * np.exp(-t * 4.5)
        sig = 0.7 * np.sin(phase) + 0.3 * np.sin(2 * phase)
        return (sig * env * 0.45).astype(np.float32)
    if sfx_id == "sparkle":
        t = np.linspace(0, 0.55, int(SR * 0.55), endpoint=False, dtype=np.float32)
        sig = np.zeros_like(t)
        for idx, f in enumerate((1318.5, 1568.0, 2093.0, 2637.0, 3136.0)):
            t0 = idx * 0.055
            m = t >= t0
            dt = t[m] - t0
            sig[m] += np.sin(2 * np.pi * f * dt) * np.minimum(1.0, dt / 0.005) * np.exp(-dt * 10.0) * 0.25
        return sig.astype(np.float32)
    # 기본 pop
    t = np.linspace(0, 0.18, int(SR * 0.18), endpoint=False, dtype=np.float32)
    freq = 520.0 + 460.0 * (1.0 - np.exp(-t * 28.0))
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.minimum(1.0, t / 0.008) * np.exp(-t * 20.0)
    tone = 0.65 * np.sin(phase) + 0.35 * np.sin(2 * np.pi * 1480.0 * t) * np.exp(-t * 28.0)
    return (tone * env * 0.45).astype(np.float32)


def ensure_sfx(sfx_id: str) -> Path:
    valid = {x["id"] for x in SFX_CATALOG}
    sid = sfx_id if sfx_id in valid else "pop"
    p = SFX_DIR / f"{sid}.wav"
    if p.is_file() and p.stat().st_size > 1000:
        return p
    return _write_stereo_wav(p, _synth_sfx(sid), sr=SR)


def ensure_pop_sfx() -> Path:
    return ensure_sfx("pop")


def _synth_bgm(bgm_id: str) -> np.ndarray:
    """16초 심리스 루프 배경음 합성 (48kHz 모노 → 스테레오 저장)."""
    dur = 16.0
    n = int(SR * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    sig = np.zeros(n, dtype=np.float32)

    if bgm_id == "upbeat_variety":
        # 경쾌한 C-G-Am-F 플럭 코드 + 가벼운 킥 비트 (120 BPM = 0.5초/박)
        chords = [(261.63, 329.63, 392.00), (196.00, 246.94, 392.00), (220.00, 261.63, 329.63), (174.61, 220.00, 349.23)]
        for bar in range(8):
            ch = chords[bar % 4]
            for beat in range(4):
                t0 = bar * 2.0 + beat * 0.5
                i0 = int(t0 * SR)
                ln = min(int(0.45 * SR), n - i0)
                if ln <= 0:
                    continue
                dt = np.arange(ln, dtype=np.float32) / SR
                env = np.minimum(1.0, dt / 0.008) * np.exp(-dt * 7.5)
                note = sum(np.sin(2 * np.pi * f * dt) for f in ch) * 0.14
                # 부드러운 킥
                kick = np.sin(2 * np.pi * (95.0 * np.exp(-dt * 18.0) + 45.0) * dt) * np.exp(-dt * 14.0) * (0.28 if beat % 2 == 0 else 0.10)
                sig[i0: i0 + ln] += (note * env + kick)
    elif bgm_id == "night_chill":
        # 밤거리 감성 신스 패드 (Dm9 - G13 - Cmaj9 - Am9)
        chords = [(146.83, 220.00, 261.63, 329.63), (196.00, 246.94, 329.63, 349.23),
                  (130.81, 196.00, 246.94, 293.66), (110.00, 196.00, 246.94, 329.63)]
        for bar in range(4):
            ch = chords[bar]
            i0 = int(bar * 4.0 * SR)
            ln = min(int(4.0 * SR), n - i0)
            dt = np.arange(ln, dtype=np.float32) / SR
            env = np.minimum(1.0, dt / 0.35) * np.minimum(1.0, (4.0 - dt) / 0.35)
            pad = sum(np.sin(2 * np.pi * f * dt) + 0.25 * np.sin(2 * np.pi * (f * 2.003) * dt) for f in ch) * 0.09
            sig[i0: i0 + ln] += pad * env
    elif bgm_id == "tension_pulse":
        # 긴장감 펄스 베이스 + 하이햇 리듬
        for step in range(32):
            i0 = int(step * 0.5 * SR)
            ln = min(int(0.45 * SR), n - i0)
            dt = np.arange(ln, dtype=np.float32) / SR
            f = 73.42 if (step % 8) < 6 else 82.41
            bass = np.sin(2 * np.pi * f * dt) * np.minimum(1.0, dt / 0.01) * np.exp(-dt * 6.0) * 0.32
            tick = np.sin(2 * np.pi * 1200.0 * dt) * np.exp(-dt * 45.0) * 0.08
            sig[i0: i0 + ln] += bass + tick
    else:
        # 기본 lofi_warm: 따뜻한 Fmaj7 - Em7 - Dm7 - Cmaj7 일렉트릭 피아노 루프
        chords = [(174.61, 220.00, 261.63, 329.63), (164.81, 196.00, 246.94, 293.66),
                  (146.83, 174.61, 220.00, 261.63), (130.81, 164.81, 196.00, 246.94)]
        for bar in range(4):
            ch = chords[bar]
            i0 = int(bar * 4.0 * SR)
            ln = min(int(4.0 * SR), n - i0)
            dt = np.arange(ln, dtype=np.float32) / SR
            env = np.minimum(1.0, dt / 0.04) * np.exp(-dt * 0.45) * np.minimum(1.0, (4.0 - dt) / 0.15)
            ep = sum(np.sin(2 * np.pi * f * dt) + 0.18 * np.sin(2 * np.pi * (f * 2.0) * dt) * np.exp(-dt * 2.5) for f in ch) * 0.11
            sig[i0: i0 + ln] += ep * env

    # 루프 경계 클릭 방지 페이드(20ms)
    fade = int(SR * 0.02)
    sig[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
    sig[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    return np.clip(sig, -0.9, 0.9).astype(np.float32)


def ensure_bgm(bgm_id: str) -> Path:
    valid = {x["id"] for x in BGM_CATALOG}
    bid = bgm_id if bgm_id in valid else "lofi_warm"
    p = BGM_DIR / f"{bid}.wav"
    if p.is_file() and p.stat().st_size > 10000:
        return p
    return _write_stereo_wav(p, _synth_bgm(bid), sr=SR)
