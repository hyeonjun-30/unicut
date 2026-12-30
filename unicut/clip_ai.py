"""초경량 로컬 시각 의미 AI — OpenAI CLIP ViT-B/32 int8 ONNX (MIT License, 84.5MB).

저사양 PC(CPU 전용 · GTX 1060 3GB)에서도 추가 파이썬 패키지(torch, transformers, opencv) 없이
이미 설치된 onnxruntime + numpy 만으로 영상 프레임의 '시각적 의미'를 이해합니다.

하는 일
  1) 512차원 시각 의미 임베딩(image_embeds) 추출 (CPU 기준 1장당 약 0.08초)
  2) 장면 의미 급변도(semantic_change): 단순 카메라 흔들림이 아니라
     "화면의 상황·장면 의미가 실제로 확 바뀐 순간"을 코사인 거리로 포착
  3) 시각 취향 프로토타입 비교: 사용자가 '넣기' 한 클립들의 화면 분위기(512차원)와
     닮은 장면에 자동 가점
  4) 시각 MMR 다양성: 똑같은 배경·구도만 5개 몰리지 않게 시각적으로 다채로운 후보 선별

오프라인이거나 모델 받기·추론에 실패하면 분석을 멈추지 않고 로그만 남긴 뒤 기본 분석으로 이어갑니다.
"""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path

import numpy as np

from .aspects import log
from .paths import MODEL_DIR

CLIP_URL = os.environ.get(
    "UNICUT_CLIP_URL",
    "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_int8.onnx",
)
CLIP_FILENAME = "clip_vision_int8.onnx"
IMG_SIZE = 224

# OpenAI CLIP 공식 RGB 정규화 상수
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(1, 3, 1, 1)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(1, 3, 1, 1)

_SESSION = None
_SESSION_PATH: str | None = None


def model_path() -> Path:
    return MODEL_DIR / CLIP_FILENAME


def ensure_model(auto_download: bool = True) -> Path | None:
    """clip_vision_int8.onnx (84.5MB, MIT)를 data/models 에 1회만 내려받습니다."""
    p = model_path()
    if p.is_file() and p.stat().st_size > 20_000_000:
        return p
    if not auto_download or os.environ.get("UNICUT_OFFLINE"):
        return None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".onnx.tmp")
        log.info("시각 의미 AI(CLIP ViT-B/32 int8, 84MB) 받는 중: %s", CLIP_URL)
        req = urllib.request.Request(CLIP_URL, headers={"User-Agent": "unicut-clip-ai"})
        with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
            while True:
                buf = r.read(1 << 19)
                if not buf:
                    break
                f.write(buf)
        if tmp.stat().st_size < 20_000_000:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(p)
        log.info("시각 의미 AI 준비 완료: %s", p)
        return p
    except Exception as e:
        log.info("시각 의미 AI 받기 실패 (기본 분석으로 계속): %s", e)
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
        log.info("시각 의미 AI 불러오기 실패 (기본 분석으로 계속): %s", e)
        return None


def preprocess_bgr_frames(frames_bgr: list[np.ndarray]) -> np.ndarray:
    """임의 크기 BGR uint8 프레임 리스트 → CLIP 입력 [N, 3, 224, 224] float32 (OpenCV 불필요)."""
    batch = np.empty((len(frames_bgr), 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)
    for idx, f in enumerate(frames_bgr):
        h, w = f.shape[:2]
        ys = np.linspace(0, h - 1, IMG_SIZE).astype(np.int32)
        xs = np.linspace(0, w - 1, IMG_SIZE).astype(np.int32)
        # BGR → RGB + 224x224 리샘플링 + [0, 1] 정규화
        rgb = f[np.ix_(ys, xs)][:, :, ::-1].astype(np.float32) / 255.0
        batch[idx] = np.transpose(rgb, (2, 0, 1))
    return (batch - CLIP_MEAN) / CLIP_STD


def encode_frames(frames_bgr: list[np.ndarray], session=None) -> dict | None:
    """프레임 리스트 → 512차원 정규화 평균 임베딩 + 장면 의미 급변도(semantic_change, 0~1)."""
    if session is None or not frames_bgr:
        return None
    blob = preprocess_bgr_frames(frames_bgr)
    in_name = session.get_inputs()[0].name
    outs = session.run(None, {in_name: blob})
    embs = outs[0].astype(np.float32)  # (N, 512)
    if embs.ndim != 2 or embs.shape[0] == 0:
        return None
    norms = np.linalg.norm(embs, axis=1, keepdims=True) + 1e-8
    unit = embs / norms

    mean_v = unit.mean(axis=0)
    mn = float(np.linalg.norm(mean_v))
    mean_unit = (mean_v / (mn + 1e-8)).astype(np.float32)

    sem_change = 0.0
    if len(unit) >= 2:
        # 연속 프레임 간 코사인 거리 (0=완전 동일 장면, 1=완전 다른 장면)
        sims = np.sum(unit[1:] * unit[:-1], axis=1)
        dists = np.clip(1.0 - sims, 0.0, 1.0)
        # 일반적인 브이로그 장면 전환 거리는 0.08~0.40 범위
        raw = 0.5 * float(np.mean(dists)) + 0.5 * float(np.max(dists))
        sem_change = round(float(np.clip(raw / 0.35, 0.0, 1.0)), 3)

    return {"embedding": mean_unit, "semantic_change": sem_change}


def visual_mmr_rerank(items: list[dict], embs: dict[int, np.ndarray], count: int, lam: float = 0.84) -> list[dict]:
    """CLIP 512차원 시각 임베딩 기반 MMR 다양성 재정렬 (1등 유지, 2등부터 시각 중복 억제)."""
    if len(items) <= 1 or not embs:
        return items[:count]
    ordered = sorted(items, key=lambda x: -float(x["score"]))
    max_sc = float(ordered[0]["score"]) or 1.0
    chosen = [ordered[0]]
    remain = ordered[1:]
    while remain and len(chosen) < count:
        best_it, best_val = remain[0], -1e9
        for it in remain:
            rel = float(it["score"]) / max_sc
            v = embs.get(id(it))
            if v is not None:
                sims = [float(np.dot(v, embs[id(c)])) for c in chosen if id(c) in embs]
                max_sim = max(sims) if sims else 0.0
            else:
                max_sim = 0.0
            val = lam * rel - (1.0 - lam) * max_sim
            if val > best_val:
                best_val, best_it = val, it
        chosen.append(best_it)
        remain.remove(best_it)
    return chosen


def cosine_sim(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None or len(a) != len(b):
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(a, b) / (na * nb))
