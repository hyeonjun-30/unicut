"""초경량 로컬 오디오 이벤트 AI — Google YAMNet ONNX (Apache-2.0).

추가 파이썬 패키지 설치 없이, faster-whisper 와 함께 설치된 onnxruntime + numpy 만 사용합니다.
  - 모델 크기: 약 15.3MB (data/models/yamnet.onnx 에 처음 한 번만 받아서 재사용)
  - 입력: 16kHz 모노 원시 파형(waveform) — Mel 스펙트로그램 프론트엔드가 모델 안에 내장
  - 출력:
      1) AudioSet 521종 이벤트 확률 (0.48초 프레임 단위)
         · 웃음(Laughter/Giggle/Snicker/Belly laugh/Chuckle)
         · 환호·흥분(Cheering/Applause/Screaming/Shout/Whoop/Yell/Gasp)
         · 음악·노래(Music/Singing/Background music) → 저작권 BGM 경고
      2) 1024차원 오디오 임베딩 → 사용자가 '넣기' 한 클립과 소리 분위기 유사도(Prototypical) 비교

오프라인이거나 모델 받기·추론에 실패하면 분석 전체를 멈추지 않고 로그만 남긴 뒤 기본 신호로 이어갑니다.
"""
from __future__ import annotations

import os
import urllib.request
import wave
from pathlib import Path

import numpy as np

from .aspects import log
from .paths import MODEL_DIR

YAMNET_URL = os.environ.get(
    "UNICUT_YAMNET_URL",
    "https://huggingface.co/andrelgomes/yamnet-onnx/resolve/main/yamnet.onnx",
)
YAMNET_FILENAME = "yamnet.onnx"

# Google 공식 yamnet_class_map.csv 기준 521 클래스 인덱스
SPEECH_IDX = (0,)
LAUGH_IDX = (13, 14, 15, 16, 17, 18)       # Laughter, Baby laughter, Giggle, Snicker, Belly laugh, Chuckle
EXCITE_IDX = (6, 8, 9, 11, 39, 61, 62)     # Shout, Whoop, Yell, Screaming, Gasp, Cheering, Applause
MUSIC_IDX = (24, 132, 262)                 # Singing, Music, Background music

_SESSION = None
_SESSION_PATH: str | None = None


def model_path() -> Path:
    return MODEL_DIR / YAMNET_FILENAME


def ensure_model(auto_download: bool = True) -> Path | None:
    """yamnet.onnx 파일이 없으면 한 번 내려받습니다 (.tmp → 원자적 교체)."""
    p = model_path()
    if p.is_file() and p.stat().st_size > 1_000_000:
        return p
    if not auto_download or os.environ.get("UNICUT_OFFLINE"):
        return None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".onnx.tmp")
        log.info("오디오 이벤트 AI(YAMNet ONNX, 15MB) 받는 중: %s", YAMNET_URL)
        req = urllib.request.Request(YAMNET_URL, headers={"User-Agent": "unicut-audio-ai"})
        with urllib.request.urlopen(req, timeout=45) as r, open(tmp, "wb") as f:
            while True:
                buf = r.read(1 << 18)
                if not buf:
                    break
                f.write(buf)
        if tmp.stat().st_size < 1_000_000:
            tmp.unlink(missing_ok=True)
            log.info("오디오 이벤트 AI 파일 크기가 비정상이라 건너뜁니다.")
            return None
        tmp.replace(p)
        log.info("오디오 이벤트 AI 준비 완료: %s", p)
        return p
    except Exception as e:
        log.info("오디오 이벤트 AI 받기 실패 (기본 분석으로 계속): %s", e)
        return None


def _load_session(auto_download: bool = True):
    global _SESSION, _SESSION_PATH
    p = ensure_model(auto_download=auto_download)
    if p is None:
        return None
    sp = str(p)
    if _SESSION is not None and _SESSION_PATH == sp:
        return _SESSION
    try:
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2)))
        so.inter_op_num_threads = 1
        _SESSION = ort.InferenceSession(sp, sess_options=so, providers=["CPUExecutionProvider"])
        _SESSION_PATH = sp
        return _SESSION
    except Exception as e:
        log.info("오디오 이벤트 AI 불러오기 실패 (기본 분석으로 계속): %s", e)
        return None


def _read_wav_slice(wav_path: str, a: float, b: float) -> np.ndarray:
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        n_total = w.getnframes()
        start_f = max(0, min(int(a * sr), n_total))
        end_f = max(start_f, min(int(b * sr), n_total))
        w.setpos(start_f)
        buf = w.readframes(end_f - start_f)
    if not buf:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0


def score_waveform(wav: np.ndarray, session=None) -> dict | None:
    """16kHz float32 파형(1D) → 웃음·환호·음악 점수 및 1024차원 정규화 임베딩."""
    if session is None or len(wav) < 16000:
        return None
    # 메모리 보호: 긴 구간은 최대 60초 단위로 쪼개 추론
    in_name = session.get_inputs()[0].name
    chunk_len = 16000 * 60
    all_scores = []
    all_embs = []
    for pos in range(0, len(wav), chunk_len):
        part = wav[pos: pos + chunk_len].astype(np.float32, copy=False)
        if len(part) < 16000:
            if not all_scores:
                part = np.pad(part, (0, 16000 - len(part)))
            else:
                break
        outs = session.run(None, {in_name: part})
        all_scores.append(outs[0])
        if len(outs) > 1:
            all_embs.append(outs[1])
    if not all_scores:
        return None
    scores = np.concatenate(all_scores, axis=0)  # (frames, 521)
    if scores.ndim != 2 or scores.shape[1] < 263:
        return None

    laugh_f = scores[:, LAUGH_IDX].max(axis=1)
    excite_f = scores[:, EXCITE_IDX].max(axis=1)
    music_f = scores[:, MUSIC_IDX].max(axis=1)
    speech_f = scores[:, SPEECH_IDX].max(axis=1)

    # 상위 20% 프레임 평균(순간 웃음·환호 포착) + 전체 평균(지속 BGM 판별)
    k_top = max(1, len(laugh_f) // 5)
    laugh = float(np.sort(laugh_f)[-k_top:].mean())
    excite = float(np.sort(excite_f)[-k_top:].mean())
    music_mean = float(music_f.mean())
    music_ratio = float(np.mean(music_f >= 0.45))
    speech_mean = float(speech_f.mean())

    emb_vec = None
    if all_embs:
        embs = np.concatenate(all_embs, axis=0)
        m = embs.mean(axis=0).astype(np.float32)
        norm = float(np.linalg.norm(m))
        emb_vec = (m / (norm + 1e-8)) if norm > 1e-8 else m

    return {
        "laugh": round(laugh, 3),
        "excite": round(excite, 3),
        "music": round(music_mean, 3),
        "music_ratio": round(music_ratio, 3),
        "speech": round(speech_mean, 3),
        "bgm_warn": bool(music_mean >= 0.42 and music_ratio >= 0.45),
        "embedding": emb_vec,
    }


def analyze_candidates(
    wav_path: str,
    candidates: list[dict],
    auto_download: bool = True,
) -> tuple[list[dict | None], bool]:
    """후보 리스트의 각 구간 [start, end] 에 대해 YAMNet 오디오 이벤트를 분석합니다.

    반환: (후보별 결과 리스트, AI 활성화 여부)
    """
    if not candidates:
        return [], False
    sess = _load_session(auto_download=auto_download)
    if sess is None:
        return [None] * len(candidates), False

    results: list[dict | None] = []
    for c in candidates:
        try:
            wav = _read_wav_slice(wav_path, float(c["start"]), float(c["end"]))
            results.append(score_waveform(wav, session=sess))
        except Exception as e:
            log.info("후보 구간 오디오 AI 분석 실패: %s", e)
            results.append(None)
    return results, True


def cosine_sim(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None or len(a) != len(b):
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(a, b) / (na * nb))
