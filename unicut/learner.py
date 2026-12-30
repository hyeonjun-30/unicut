"""로컬 개인화 학습기 — 가중치(Pairwise LTR) · 컷 호흡(Boundary) · 오디오 취향 임베딩(Prototypical) · 사용자 요구 설정.

사용자가 영상을 넣으면서 클릭(넣기/빼기)·구간 조절·요구 문장으로 피드백할수록
이 PC 안에서만 점점 내 방송 스타일에 맞춰 정확해집니다.

원칙
  - 외부 AI·서버 없음. numpy 만 써서 CPU 에서 0.05초 안에 끝납니다.
  - 결정론적 알고리즘 → 같은 데이터면 항상 완전히 같은 결과가 나옵니다.
  - 사전 분포(L2 정규화 중심)를 기본 WEIGHTS / SHAPES 에 두고 신뢰도 혼합 + 안전 범위를 걸어
    피드백이 적을 때 망가지지 않게 합니다.
"""
from __future__ import annotations

import re
import time

import numpy as np

from . import db
from .paths import DATA_DIR, WORK_DIR

KEYS = ("audio", "speech", "chat", "donation")
SETTING_KEY = "learned_weights"
PREFS_KEY = "ai_prefs"
PROTO_PATH = DATA_DIR / "taste_proto.npy"
VISUAL_PROTO_PATH = DATA_DIR / "visual_proto.npy"

MIN_PAIRS = 5          # 이 미만이면 학습을 켜지 않고 기본 가중치 유지
FULL_TRUST_PAIRS = 40  # 이 이상이면 학습 결과를 100% 반영 (미만이면 기본값과 부드럽게 혼합)
MIN_WEIGHT = 0.2
MAX_WEIGHT = 4.0

MIN_BOUNDARY_SAMPLES = 3
FULL_TRUST_BOUNDARIES = 15

DEFAULT_PREFS = {
    "audio_ai": "auto",     # auto(모든 PC 기본 ON) / on / off
    "vision_ai": "auto",    # auto(모든 PC 기본 ON — 얼굴 자동 추적 + 화면 움직임) / on / off
    "clip_ai": "auto",      # auto(모든 PC 기본 ON — CLIP ViT-B/32 시각 의미 · 화면 취향 학습) / on / off
    "max_short_sec": 59,    # 쇼츠 최대 길이 (15~59초)
    "bgm_penalty": True,    # BGM(저작권 음악) 구간 감점 및 경고
    "laugh_boost": True,    # 웃음·환호 가점
    "diversity": True,      # MMR 다양성 선택
    "note": "",             # 사용자가 적은 요구 문장 (예: "30초 이하로, 웃음 많고 BGM은 빼줘")
}


def _base(defaults: dict[str, float] | None = None) -> dict[str, float]:
    if defaults is None:
        from .analyze import WEIGHTS
        defaults = WEIGHTS
    return {k: float(defaults.get(k, 1.0)) for k in KEYS}


def _base_shapes() -> dict:
    from .analyze import SHAPES
    return {k: dict(v) for k, v in SHAPES.items()}


# ---------- 사용자 요구 프로필 ----------
def parse_request_note(note: str) -> dict:
    """사용자가 한국어로 적은 요구 문장에서 적용 가능한 설정을 결정론적으로 추출합니다.

    예: "30초 이하로, 웃음 위주, BGM 빼줘" → max_short_sec=30, laugh_boost=True, bgm_penalty=True
    """
    text = (note or "").strip()
    if not text:
        return {}
    out: dict = {}
    # "30초 이하", "최대 40초", "45초 이내", "25초 짧게" 등
    m = re.search(r"(\d{2})\s*초\s*(이하|이내|까지|미만|짧)", text) or re.search(r"최대\s*(\d{2})\s*초", text)
    if m:
        sec = max(15, min(59, int(m.group(1))))
        out["max_short_sec"] = sec
    if any(k in text for k in ("짧게", "숏폼", "빠르게")) and "max_short_sec" not in out:
        out["max_short_sec"] = 35
    if any(k in text for k in ("bgm 빼", "배경음악 빼", "음악 빼", "노래 빼", "저작권")):
        out["bgm_penalty"] = True
    elif any(k in text for k in ("bgm 허용", "음악 포함", "노래 포함", "노래방")):
        out["bgm_penalty"] = False
    if any(k in text for k in ("웃음", "환호", "리액션", "텐션")):
        out["laugh_boost"] = True
    if any(k in text for k in ("다양하게", "골고루")):
        out["diversity"] = True
    if any(k in text for k in ("얼굴 추적", "얼굴 따라", "캠 맞춤")):
        out["vision_ai"] = "on"
    elif any(k in text for k in ("얼굴 추적 끄", "가운데 고정")):
        out["vision_ai"] = "off"
    return out


def get_prefs() -> dict:
    saved = db.get_setting(PREFS_KEY)
    out = dict(DEFAULT_PREFS)
    if isinstance(saved, dict):
        for k in DEFAULT_PREFS:
            if k in saved and saved[k] is not None:
                out[k] = saved[k]
    out["max_short_sec"] = max(15, min(59, int(out.get("max_short_sec") or 59)))
    if out.get("audio_ai") not in ("auto", "on", "off"):
        out["audio_ai"] = "auto"
    if out.get("vision_ai") not in ("auto", "on", "off"):
        out["vision_ai"] = "auto"
    if out.get("clip_ai") not in ("auto", "on", "off"):
        out["clip_ai"] = "auto"
    return out


def set_prefs(changes: dict) -> tuple[dict, dict]:
    """사용자 요구 설정을 저장합니다. note 가 있으면 자동 파싱 결과도 함께 반영합니다."""
    cur = get_prefs()
    applied = {}
    if "note" in changes:
        cur["note"] = str(changes.get("note") or "").strip()[:200]
        parsed = parse_request_note(cur["note"])
        for k, v in parsed.items():
            # 사용자가 같은 요청에서 명시적으로 직접 넘긴 값이 없으면 파싱 결과 반영
            if k not in changes:
                cur[k] = v
                applied[k] = v
    for k in ("audio_ai", "vision_ai", "clip_ai", "max_short_sec", "bgm_penalty", "laugh_boost", "diversity"):
        if k in changes and changes[k] is not None:
            cur[k] = changes[k]
    cur["max_short_sec"] = max(15, min(59, int(cur["max_short_sec"])))
    cur["bgm_penalty"] = bool(cur["bgm_penalty"])
    cur["laugh_boost"] = bool(cur["laugh_boost"])
    cur["diversity"] = bool(cur["diversity"])
    if cur["audio_ai"] not in ("auto", "on", "off"):
        cur["audio_ai"] = "auto"
    if cur["vision_ai"] not in ("auto", "on", "off"):
        cur["vision_ai"] = "auto"
    if cur["clip_ai"] not in ("auto", "on", "off"):
        cur["clip_ai"] = "auto"
    db.set_setting(PREFS_KEY, cur)
    return cur, applied


# ---------- 1) Pairwise 가중치 학습 (RankNet) ----------
def _collect_pairs_from_db() -> tuple[list[tuple[dict, dict]], int]:
    """같은 프로젝트·같은 종류(short/highlight) 안에서 (넣기, 빼기) 쌍을 만듭니다."""
    pairs: list[tuple[dict, dict]] = []
    used_projects = 0
    for p in db.list_projects():
        cands = db.candidates(p["id"])
        project_had_pair = False
        for kind in ("short", "highlight"):
            pos = [c["reasons"] for c in cands if c["kind"] == kind and c.get("picked") and isinstance(c.get("reasons"), dict)]
            neg = [c["reasons"] for c in cands if c["kind"] == kind and not c.get("picked") and isinstance(c.get("reasons"), dict)]
            if pos and neg:
                project_had_pair = True
                for a in pos:
                    for b in neg:
                        pairs.append((a, b))
        if project_had_pair:
            used_projects += 1
    return pairs, used_projects


def fit_pairs(
    pairs: list[tuple[dict, dict]],
    defaults: dict[str, float] | None = None,
    steps: int = 300,
    lr: float = 0.25,
    l2: float = 0.15,
) -> tuple[dict[str, float], dict]:
    """(넣기 reasons, 빼기 reasons) 쌍으로 양수 가중치를 학습하는 순수 함수."""
    base_d = _base(defaults)
    w0 = np.array([base_d[k] for k in KEYS], dtype=np.float64)
    n = len(pairs)
    if n < MIN_PAIRS:
        return base_d, {"pairs": n, "active": False, "trust": 0.0, "present": {}}

    diffs = np.zeros((n, len(KEYS)), dtype=np.float64)
    present_counts = np.zeros(len(KEYS), dtype=np.int64)
    for row_idx, (pos, neg) in enumerate(pairs):
        for j, k in enumerate(KEYS):
            if k in pos and k in neg:
                diffs[row_idx, j] = float(pos[k]) - float(neg[k])
                present_counts[j] += 1

    if not np.any(present_counts > 0):
        return base_d, {"pairs": n, "active": False, "trust": 0.0, "present": {k: 0 for k in KEYS}}

    # RankNet / Pairwise Logistic Regression:
    #   L(w) = mean(log(1 + exp(-w^T (x+ - x-)))) + (l2 / 2) * ||w - w0||^2
    w = w0.copy()
    mask = (present_counts >= MIN_PAIRS).astype(np.float64)
    for _ in range(steps):
        margin = np.clip(diffs @ w, -30.0, 30.0)
        p_wrong = 1.0 / (1.0 + np.exp(margin))
        grad = -(diffs.T @ p_wrong) / n + l2 * (w - w0)
        grad *= mask
        w = np.clip(w - lr * grad, MIN_WEIGHT, MAX_WEIGHT)

    trust = min(1.0, n / FULL_TRUST_PAIRS)
    blended = np.clip(w0 + (w - w0) * trust, MIN_WEIGHT, MAX_WEIGHT)
    weights = {k: round(float(blended[j]), 3) for j, k in enumerate(KEYS)}
    meta = {
        "pairs": n,
        "active": True,
        "trust": round(float(trust), 3),
        "present": {k: int(present_counts[j]) for j, k in enumerate(KEYS)},
    }
    return weights, meta


# ---------- 2) 사용자 컷 호흡 학습 (Boundary Offset Learning) ----------
def fit_boundaries(samples: dict[str, list[tuple[float, float]]], base_shapes: dict | None = None) -> dict:
    """사용자가 '넣기' 한 후보들의 (봉우리 앞 초, 봉우리 뒤 초) 로 기본 컷 호흡을 보정합니다."""
    shapes = {k: dict(v) for k, v in (base_shapes or _base_shapes()).items()}
    learned: dict = {}
    for kind in ("short", "highlight"):
        pts = samples.get(kind) or []
        if len(pts) < MIN_BOUNDARY_SAMPLES:
            continue
        befs = [max(4.0, min(50.0, b)) for b, _ in pts]
        afts = [max(4.0, min(45.0, a)) for _, a in pts]
        trust = min(1.0, len(pts) / FULL_TRUST_BOUNDARIES)
        b0, a0 = float(shapes[kind]["before"]), float(shapes[kind]["after"])
        b_new = round(b0 + (float(np.median(befs)) - b0) * trust, 1)
        a_new = round(a0 + (float(np.median(afts)) - a0) * trust, 1)
        learned[kind] = {"before": b_new, "after": a_new, "samples": len(pts)}
    return learned


def _collect_boundaries_from_db() -> dict[str, list[tuple[float, float]]]:
    samples: dict[str, list[tuple[float, float]]] = {"short": [], "highlight": []}
    for p in db.list_projects():
        for c in db.candidates(p["id"]):
            if not c.get("picked"):
                continue
            kind = c.get("kind")
            if kind not in samples:
                continue
            pk = float(c["peak"])
            bef = pk - float(c["start"])
            aft = float(c["end"]) - pk
            if 3.0 <= bef <= 60.0 and 3.0 <= aft <= 60.0:
                samples[kind].append((bef, aft))
    return samples


# ---------- 3) 1024차원 오디오 임베딩 취향 프로토타입 (Prototypical) ----------
def _fit_prototype_from_db(npz_name: str, out_path) -> int:
    """후보별 임베딩(.npz)과 넣기/빼기로 취향 프로토타입 벡터를 계산합니다 (오디오 1024차원 · CLIP 시각 512차원 공통)."""
    pos_vecs: list[np.ndarray] = []
    neg_vecs: list[np.ndarray] = []
    for p in db.list_projects():
        emb_file = WORK_DIR / f"p{p['id']}" / npz_name
        if not emb_file.exists():
            continue
        try:
            with np.load(emb_file) as data:
                for c in db.candidates(p["id"]):
                    key = f"k_{c['kind']}_{int(round(float(c['peak'])))}"
                    if key not in data:
                        continue
                    v = data[key].astype(np.float32)
                    if c.get("picked"):
                        pos_vecs.append(v)
                    else:
                        neg_vecs.append(v)
        except Exception:
            continue
    if len(pos_vecs) < 2:
        out_path.unlink(missing_ok=True)
        return 0
    proto = np.mean(pos_vecs, axis=0)
    if neg_vecs:
        proto = proto - 0.5 * np.mean(neg_vecs, axis=0)
    norm = float(np.linalg.norm(proto))
    if norm < 1e-8:
        out_path.unlink(missing_ok=True)
        return 0
    proto = (proto / norm).astype(np.float32)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp.npy")
    np.save(tmp, proto)
    tmp.replace(out_path)
    return len(pos_vecs)


def _fit_audio_prototype_from_db() -> int:
    return _fit_prototype_from_db("audio_emb.npz", PROTO_PATH)


def _fit_visual_prototype_from_db() -> int:
    return _fit_prototype_from_db("visual_emb.npz", VISUAL_PROTO_PATH)


def load_audio_prototype() -> np.ndarray | None:
    if not PROTO_PATH.exists():
        return None
    try:
        return np.load(PROTO_PATH)
    except Exception:
        return None


def load_visual_prototype() -> np.ndarray | None:
    if not VISUAL_PROTO_PATH.exists():
        return None
    try:
        return np.load(VISUAL_PROTO_PATH)
    except Exception:
        return None


# ---------- 외부 인터페이스 ----------
def active_weights(defaults: dict[str, float] | None = None) -> dict[str, float]:
    base_d = _base(defaults)
    saved = db.get_setting(SETTING_KEY)
    if not isinstance(saved, dict) or not saved.get("active"):
        return base_d
    w = saved.get("weights") or {}
    return {k: float(w.get(k, base_d[k])) for k in KEYS}


def active_shapes(prefs: dict | None = None) -> dict:
    """학습된 컷 호흡 + 사용자 요구(쇼츠 최대 길이)를 반영한 SHAPES 를 돌려줍니다."""
    shapes = _base_shapes()
    saved = db.get_setting(SETTING_KEY)
    if isinstance(saved, dict):
        b = saved.get("boundaries") or {}
        for kind in ("short", "highlight"):
            if kind in b:
                shapes[kind]["before"] = float(b[kind]["before"])
                shapes[kind]["after"] = float(b[kind]["after"])
    pr = prefs or get_prefs()
    max_s = max(15, min(59, int(pr.get("max_short_sec") or 59)))
    shapes["short"]["max"] = max_s
    if shapes["short"]["before"] + shapes["short"]["after"] > max_s:
        ratio = shapes["short"]["before"] / max(1.0, shapes["short"]["before"] + shapes["short"]["after"])
        shapes["short"]["before"] = round(max_s * ratio, 1)
        shapes["short"]["after"] = round(max_s * (1.0 - ratio), 1)
    return shapes


def fit_from_db(defaults: dict[str, float] | None = None) -> dict:
    """DB 전체의 넣기/빼기·컷 조절·오디오 임베딩으로 취향 모델을 다시 학습합니다."""
    base_d = _base(defaults)
    pairs, used_projects = _collect_pairs_from_db()
    weights, meta = fit_pairs(pairs, defaults=base_d)
    boundaries = fit_boundaries(_collect_boundaries_from_db())
    proto_n = _fit_audio_prototype_from_db()
    vis_proto_n = _fit_visual_prototype_from_db()
    record = {
        "weights": weights,
        "base_weights": base_d,
        "pairs": meta["pairs"],
        "projects": used_projects,
        "active": meta["active"] or bool(boundaries) or proto_n >= 2 or vis_proto_n >= 2,
        "trust": meta["trust"],
        "present": meta["present"],
        "boundaries": boundaries,
        "audio_proto_samples": proto_n,
        "visual_proto_samples": vis_proto_n,
        "updated_at": round(time.time(), 2),
    }
    db.set_setting(SETTING_KEY, record)
    return {**record, "prefs": get_prefs()}


def status(defaults: dict[str, float] | None = None) -> dict:
    base_d = _base(defaults)
    saved = db.get_setting(SETTING_KEY)
    pairs, used_projects = _collect_pairs_from_db()
    prefs = get_prefs()
    if isinstance(saved, dict) and saved.get("active"):
        return {
            **saved,
            "base_weights": base_d,
            "available_pairs": len(pairs),
            "available_projects": used_projects,
            "prefs": prefs,
        }
    return {
        "weights": base_d,
        "base_weights": base_d,
        "pairs": 0,
        "projects": 0,
        "active": False,
        "trust": 0.0,
        "present": {},
        "boundaries": {},
        "audio_proto_samples": 0,
        "updated_at": None,
        "available_pairs": len(pairs),
        "available_projects": used_projects,
        "prefs": prefs,
    }


def reset(defaults: dict[str, float] | None = None) -> dict:
    db.set_setting(SETTING_KEY, None)
    PROTO_PATH.unlink(missing_ok=True)
    VISUAL_PROTO_PATH.unlink(missing_ok=True)
    return status(defaults)
