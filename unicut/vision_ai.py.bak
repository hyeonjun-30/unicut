"""초경량 비주얼 AI — OpenCV Zoo YuNet ONNX (MIT, 232KB) 얼굴 자동 추적 + 화면 움직임(Visual Motion).

추가 파이썬 패키지(opencv-python 등) 없이, 이미 있는 ffmpeg + numpy + onnxruntime 만으로 동작합니다.
  - 얼굴 검출 모델: face_detection_yunet_2023mar.onnx (232KB, MIT License)
      · 가로(16:9) 방송을 세로(9:16) 쇼츠로 자를 때 캠/인물 얼굴 위치를 자동 검출해 crop_x 를 맞춥니다.
  - 화면 움직임(Motion):
      · 후보 구간에서 균등 샘플링한 프레임 간 차분(L1) + 밝기 변화로 역동적인 장면을 점수화합니다.
      · 오프라인이거나 얼굴 모델이 없어도 화면 움직임 분석은 항상 동작합니다.
"""
from __future__ import annotations

import os
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

from . import clip_ai
from .aspects import log
from .hardware import NO_WINDOW, ffmpeg_path
from .paths import MODEL_DIR

YUNET_URL = os.environ.get(
    "UNICUT_YUNET_URL",
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
)
YUNET_FILENAME = "yunet.onnx"
INPUT_SIZE = 640
STRIDES = (8, 16, 32)

_SESSION = None
_SESSION_PATH: str | None = None
_GRIDS: dict[int, tuple[np.ndarray, np.ndarray]] = {}


def model_path() -> Path:
    return MODEL_DIR / YUNET_FILENAME


def ensure_model(auto_download: bool = True) -> Path | None:
    """yunet.onnx (232KB, MIT)를 data/models 에 한 번만 내려받습니다."""
    p = model_path()
    if p.is_file() and p.stat().st_size > 100_000:
        return p
    if not auto_download or os.environ.get("UNICUT_OFFLINE"):
        return None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".onnx.tmp")
        log.info("얼굴 추적 AI(YuNet ONNX, 232KB) 받는 중: %s", YUNET_URL)
        req = urllib.request.Request(YUNET_URL, headers={"User-Agent": "unicut-vision-ai"})
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
            while True:
                buf = r.read(1 << 16)
                if not buf:
                    break
                f.write(buf)
        if tmp.stat().st_size < 100_000:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(p)
        log.info("얼굴 추적 AI 준비 완료: %s", p)
        return p
    except Exception as e:
        log.info("얼굴 추적 AI 받기 실패 (화면 움직임만 사용): %s", e)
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
        log.info("얼굴 추적 AI 불러오기 실패: %s", e)
        return None


def _grid(stride: int) -> tuple[np.ndarray, np.ndarray]:
    if stride not in _GRIDS:
        g = INPUT_SIZE // stride
        xs, ys = np.meshgrid(np.arange(g, dtype=np.float32), np.arange(g, dtype=np.float32))
        _GRIDS[stride] = (xs.reshape(-1), ys.reshape(-1))
    return _GRIDS[stride]


def detect_faces_bgr(frame_bgr: np.ndarray, session=None, conf_thresh: float = 0.55) -> list[dict]:
    """640x640 BGR uint8 프레임에서 얼굴 [x, y, w, h, cx, score] 목록을 벡터화 디코딩합니다."""
    if session is None or frame_bgr.shape != (INPUT_SIZE, INPUT_SIZE, 3):
        return []
    # YuNet 입력: [1, 3, 640, 640] BGR float32 (0~255, 정규화 없음)
    blob = np.transpose(frame_bgr.astype(np.float32), (2, 0, 1))[None, ...]
    in_name = session.get_inputs()[0].name
    out_names = [f"cls_{s}" for s in STRIDES] + [f"obj_{s}" for s in STRIDES] + [f"bbox_{s}" for s in STRIDES]
    outs = session.run(out_names, {in_name: blob})
    cls_list, obj_list, bbox_list = outs[0:3], outs[3:6], outs[6:9]

    boxes = []
    for idx, stride in enumerate(STRIDES):
        c = np.clip(cls_list[idx][0, :, 0], 0.0, 1.0)
        o = np.clip(obj_list[idx][0, :, 0], 0.0, 1.0)
        sc = np.sqrt(c * o)
        keep = np.where(sc >= conf_thresh)[0]
        if not len(keep):
            continue
        gx, gy = _grid(stride)
        bb = bbox_list[idx][0, keep]
        cx = (gx[keep] + bb[:, 0]) * stride
        cy = (gy[keep] + bb[:, 1]) * stride
        bw = np.exp(np.clip(bb[:, 2], -5.0, 5.0)) * stride
        bh = np.exp(np.clip(bb[:, 3], -5.0, 5.0)) * stride
        for j in range(len(keep)):
            w_val, h_val = float(bw[j]), float(bh[j])
            if w_val < 12 or h_val < 12:
                continue
            boxes.append({
                "x": float(cx[j] - w_val * 0.5),
                "y": float(cy[j] - h_val * 0.5),
                "w": w_val,
                "h": h_val,
                "cx": float(np.clip(cx[j] / INPUT_SIZE, 0.0, 1.0)),
                "area": w_val * h_val,
                "score": float(sc[keep[j]]),
            })

    # 간단한 탐욕적 NMS (점수 순)
    boxes.sort(key=lambda b: -b["score"])
    picked: list[dict] = []
    for b in boxes:
        if all(_iou(b, p) < 0.35 for p in picked):
            picked.append(b)
        if len(picked) >= 5:
            break
    return picked


def _iou(a: dict, b: dict) -> float:
    x1 = max(a["x"], b["x"])
    y1 = max(a["y"], b["y"])
    x2 = min(a["x"] + a["w"], b["x"] + b["w"])
    y2 = min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0
    union = a["area"] + b["area"] - inter
    return inter / (union + 1e-6)


def face_x_to_crop_x(face_cx: float, src_w: int, src_h: int) -> float:
    """가로 원본에서 얼굴 중심(face_cx: 0~1)이 세로 9:16 창 정중앙에 오도록 crop_x(0~1)를 계산합니다."""
    if src_w <= src_h or src_w <= 0 or src_h <= 0:
        return 0.5
    crop_w_ratio = (src_h * 9.0 / 16.0) / src_w
    if crop_w_ratio >= 0.99:
        return 0.5
    cx = (face_cx - crop_w_ratio * 0.5) / (1.0 - crop_w_ratio)
    return round(float(np.clip(cx, 0.0, 1.0)), 3)


def sample_frames_bgr(video_path: str, start: float, end: float, max_frames: int = 6) -> list[np.ndarray]:
    """ffmpeg 파이프로 [start, end] 구간에서 균등 간격 640x640 레터박스 BGR 프레임을 추출합니다."""
    dur = max(1.0, end - start)
    fps = min(1.0, max(0.15, max_frames / dur))
    vf = f"fps={fps:.4f},scale={INPUT_SIZE}:{INPUT_SIZE}:force_original_aspect_ratio=decrease,pad={INPUT_SIZE}:{INPUT_SIZE}:(ow-iw)/2:(oh-ih)/2:color=black"
    cmd = [
        ffmpeg_path(), "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, start):.2f}", "-t", f"{dur:.2f}",
        "-i", str(Path(video_path).resolve()),
        "-vf", vf, "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=25, creationflags=NO_WINDOW)
    except Exception as e:
        log.info("화면 샘플 추출 실패: %s", e)
        return []
    frame_bytes = INPUT_SIZE * INPUT_SIZE * 3
    n = len(r.stdout) // frame_bytes
    if n <= 0:
        return []
    arr = np.frombuffer(r.stdout[: n * frame_bytes], dtype=np.uint8).reshape(n, INPUT_SIZE, INPUT_SIZE, 3)
    return [arr[i] for i in range(n)]


def motion_score(frames: list[np.ndarray]) -> float:
    """연속 프레임 간 다운샘플 L1 변화량으로 화면 역동성(0~1)을 측정합니다."""
    if len(frames) < 2:
        return 0.0
    # 16배 스트라이드 다운샘플(40x40)로 초고속 계산
    small = [f[::16, ::16, :].astype(np.float32) / 255.0 for f in frames]
    diffs = [float(np.mean(np.abs(small[i] - small[i - 1]))) for i in range(1, len(small))]
    if not diffs:
        return 0.0
    # 일반적인 게임·토크 화면 변화는 0.02~0.25 사이
    raw = 0.5 * float(np.mean(diffs)) + 0.5 * float(np.max(diffs))
    return round(float(np.clip(raw / 0.22, 0.0, 1.0)), 3)


def analyze_candidates(
    video_path: str,
    candidates: list[dict],
    src_w: int,
    src_h: int,
    use_face: bool = True,
    use_clip: bool = True,
    max_frames: int = 6,
) -> tuple[list[dict], bool, bool]:
    """각 후보 구간의 화면 움직임(motion), 얼굴 중심 crop_x (YuNet), 시각 의미 임베딩·장면 전환(CLIP)을 한 번에 계산합니다."""
    if not candidates or not video_path or not Path(video_path).is_file():
        return [], False, False
    sess = _load_session(auto_download=True) if (use_face and src_w > src_h) else None
    clip_sess = clip_ai._load_session(auto_download=True) if use_clip else None
    out: list[dict] = []
    for c in candidates:
        frames = sample_frames_bgr(video_path, float(c["start"]), float(c["end"]), max_frames=max_frames)
        mot = motion_score(frames)
        crop_x = None
        face_hits = 0
        if sess is not None and frames:
            cxs: list[float] = []
            for f in frames:
                faces = detect_faces_bgr(f, session=sess)
                if faces:
                    best = max(faces, key=lambda d: d["area"] * d["score"])
                    cxs.append(best["cx"])
            face_hits = len(cxs)
            if cxs:
                med_cx = float(np.median(cxs))
                crop_x = face_x_to_crop_x(med_cx, src_w, src_h)
        clip_emb = None
        sem_change = 0.0
        if clip_sess is not None and frames:
            try:
                cr = clip_ai.encode_frames(frames[:4], session=clip_sess)
                if cr:
                    clip_emb = cr["embedding"]
                    sem_change = cr["semantic_change"]
            except Exception as e:
                log.info("CLIP 프레임 인코딩 건너뜀: %s", e)
        out.append({
            "motion": mot,
            "crop_x": crop_x,
            "face_hits": face_hits,
            "clip_emb": clip_emb,
            "semantic_change": sem_change,
        })
    return out, sess is not None, clip_sess is not None
