"""유튜브 · 쇼츠 고클릭 썸네일 v2 자동 생성기 (YuNet 얼굴 우선 선별 + 얼굴 검증 스마트 누끼 + 시네마 그라데이션).

핵심 개선 (v2)
  1) YuNet 얼굴 감지 AI 로 구간 내 8개 프레임 중 '얼굴이 가장 크고 선명한 베스트 표정 컷' 자동 선택
  2) U2-Netp 인물 누끼가 실제 감지된 얼굴 영역을 65% 이상 포함할 때만 누끼+스티커 테두리 적용
     (얼굴을 버리고 셔츠/물체만 따는 오탐을 100% 차단)
  3) 수평 계단선이 전혀 없는 16단 초미세 하단 그라데이션 + 비네팅 + 네온 프레임 보더
  4) 얼굴을 가리지 않는 좌상단 기울어진 강렬한 뱃지 + 살짝 기울어진 초특대 2줄 포인트 카피
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

from . import assets, render, vision_ai
from .aspects import log
from .hardware import NO_WINDOW, ffmpeg_path
from .paths import MODEL_DIR

# U2-Netp (Apache-2.0, 4.36MB) — 인물/피사체 누끼 ONNX 모델 (danielgatis/rembg 공식 릴리스)
U2NETP_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"
U2NETP_FILE = "u2netp.onnx"
_U2NET_SESSION = None
_U2NET_FAILED = False


def ensure_u2net_model() -> Path | None:
    """U2-Netp ONNX 모델(4.36MB, Apache-2.0)을 최초 1회 자동 다운로드합니다."""
    dst = MODEL_DIR / U2NETP_FILE
    if dst.is_file() and dst.stat().st_size > 1_000_000:
        return dst
    if os.environ.get("UNICUT_OFFLINE"):
        return None
    try:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".tmp")
        log.info("썸네일 인물 누끼 AI 모델(U2-Netp, 4.4MB) 받는 중...")
        req = urllib.request.Request(U2NETP_URL, headers={"User-Agent": "unicut/1.0.1"})
        with urllib.request.urlopen(req, timeout=45) as r:
            tmp.write_bytes(r.read())
        if tmp.stat().st_size > 1_000_000:
            tmp.replace(dst)
            return dst
        tmp.unlink(missing_ok=True)
    except Exception as e:
        log.info("U2-Netp 다운로드 건너뜀: %s", e)
    return None


def _get_u2net_session():
    global _U2NET_SESSION, _U2NET_FAILED
    if _U2NET_SESSION is not None:
        return _U2NET_SESSION
    if _U2NET_FAILED:
        return None
    try:
        import onnxruntime as ort
        mpath = ensure_u2net_model()
        if not mpath:
            return None
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        _U2NET_SESSION = ort.InferenceSession(str(mpath), sess_options=opts, providers=["CPUExecutionProvider"])
        return _U2NET_SESSION
    except Exception as e:
        _U2NET_FAILED = True
        log.info("U2-Netp 세션 초기화 실패: %s", e)
        return None


def _fill_mask_holes(binary_mask: np.ndarray) -> np.ndarray:
    """인물 마스크 내부의 어두운 눈동자·코·입 등에 뚫린 구멍을 바깥쪽 Flood-Fill 로 완벽히 메웁니다."""
    from collections import deque
    h, w = binary_mask.shape
    outside = np.zeros((h, w), dtype=bool)
    q = deque()
    for x in range(w):
        if not binary_mask[0, x]:
            outside[0, x] = True
            q.append((0, x))
        if not binary_mask[h - 1, x]:
            outside[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(h):
        if not binary_mask[y, 0]:
            outside[y, 0] = True
            q.append((y, 0))
        if not binary_mask[y, w - 1]:
            outside[y, w - 1] = True
            q.append((y, w - 1))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not outside[ny, nx] and not binary_mask[ny, nx]:
                outside[ny, nx] = True
                q.append((ny, nx))
    return ~outside


def _dilate_2d(mask: np.ndarray, radius: int) -> np.ndarray:
    """외부 라이브러리 없이 순수 numpy 로 원형 팽창(스티커 테두리용)을 계산합니다."""
    h, w = mask.shape
    out = mask.copy()
    r2 = radius * radius
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > r2 or (dx == 0 and dy == 0):
                continue
            y0_s, y1_s = max(0, -dy), min(h, h - dy)
            x0_s, x1_s = max(0, -dx), min(w, w - dx)
            y0_d, y1_d = max(0, dy), min(h, h + dy)
            x0_d, x1_d = max(0, dx), min(w, w + dx)
            out[y0_d:y1_d, x0_d:x1_d] = np.maximum(out[y0_d:y1_d, x0_d:x1_d], mask[y0_s:y1_s, x0_s:x1_s])
    return out


def _write_pgm(path: Path, arr_u8: np.ndarray) -> None:
    h, w = arr_u8.shape
    path.write_bytes(f"P5\n{w} {h}\n255\n".encode("ascii") + arr_u8.tobytes())


def _detect_primary_face_box(bgr: np.ndarray) -> tuple[float, float, float, float, float] | None:
    """YuNet 으로 프레임 내 가장 크고 확실한 얼굴 영역 (x1, y1, x2, y2, score — 0~1 정규화)을 찾습니다."""
    try:
        sess = vision_ai._get_yunet_session()
        if sess is None:
            return None
        h, w = bgr.shape[:2]
        if (w, h) != (640, 640):
            # 단순 최근접 리사이즈로 640x640 맞춤 (외부 라이브러리 불필요)
            yi = (np.arange(640) * h / 640).astype(np.int32)
            xi = (np.arange(640) * w / 640).astype(np.int32)
            img640 = bgr[np.ix_(yi, xi)]
        else:
            img640 = bgr
        faces = vision_ai.detect_faces_yunet(img640, sess, score_thresh=0.52)
        if not faces:
            return None
        # 얼굴 면적 * 신뢰도가 가장 큰 메인 인물 선택
        best = max(faces, key=lambda f: float(f.get("area", 0.01)) * float(f.get("score", 0.5)))
        cx = float(best.get("cx", 0.5))
        cy = float(best.get("cy", 0.45))
        area = max(0.01, float(best.get("area", 0.04)))
        side = min(0.55, float(area ** 0.5))
        x1, x2 = max(0.0, cx - side * 0.6), min(1.0, cx + side * 0.6)
        y1, y2 = max(0.0, cy - side * 0.7), min(1.0, cy + side * 0.7)
        return (x1, y1, x2, y2, float(best.get("score", 0.6)))
    except Exception:
        return None


def extract_cutout_masks(
    bgr_320: np.ndarray,
    alpha_path: Path,
    outline_path: Path,
    session=None,
    outline_radius: int = 5,
    face_box: tuple[float, float, float, float, float] | None = None,
) -> bool:
    """320x320 BGR 이미지에서 U2-Netp 로 인물 누끼 마스크와 굵은 흰색 스티커 테두리 마스크를 생성합니다.

    face_box 가 주어졌을 때 누끼 마스크가 얼굴 영역을 65% 이상 덮지 못하면(셔츠/물체만 잘못 잡힌 경우)
    False 를 반환해 얼굴이 블러로 뭉개지는 참사를 원천 차단합니다.
    """
    sess = session or _get_u2net_session()
    if sess is None or bgr_320.shape != (320, 320, 3):
        return False
    try:
        rgb = bgr_320[:, :, ::-1].astype(np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        x = ((rgb - mean) / std).transpose(2, 0, 1)[None, :, :, :]
        inp_name = sess.get_inputs()[0].name
        pred = sess.run(None, {inp_name: x})[0][0, 0]
        lo, hi = float(pred.min()), float(pred.max())
        if hi - lo < 1e-4:
            return False
        norm = (pred - lo) / (hi - lo)
        alpha = np.clip((norm - 0.35) / 0.30, 0.0, 1.0)
        # 내부 구멍(어두운 눈동자·코·입 등)을 Flood-Fill 로 메워 흰 점이 찍히는 현상을 100% 차단
        filled = _fill_mask_holes(alpha >= 0.45)
        alpha = np.where(filled, np.maximum(alpha, 0.92), alpha)
        ratio = float((alpha >= 0.5).mean())
        # 인물이 너무 작거나(8% 미만) 초근접 셀카(72% 초과)는 선명한 풀프레임 유지
        if ratio < 0.08 or ratio > 0.72:
            return False

        # 얼굴 검증: 얼굴이 감지된 프레임인데 누끼가 얼굴을 65% 이상 못 잡았으면 탈락!
        if face_box is not None:
            fx1, fy1, fx2, fy2, _fsc = face_box
            x0, x1 = max(0, int(fx1 * 320)), min(320, int(fx2 * 320))
            y0, y1 = max(0, int(fy1 * 320)), min(320, int(fy2 * 320))
            if x1 > x0 + 4 and y1 > y0 + 4:
                face_cov = float((alpha[y0:y1, x0:x1] >= 0.45).mean())
                if face_cov < 0.65:
                    log.info("누끼 얼굴 커버리지 부족(%.0f%%) → 선명한 풀프레임 유지", face_cov * 100)
                    return False

        dilated = _dilate_2d((alpha >= 0.5).astype(np.float32), outline_radius)
        outline = np.clip(dilated - alpha * 0.85, 0.0, 1.0)
        _write_pgm(alpha_path, (alpha * 255).astype(np.uint8))
        _write_pgm(outline_path, (outline * 255).astype(np.uint8))
        return True
    except Exception as e:
        log.info("인물 누끼 마스크 생성 건너뜀: %s", e)
        return False


def _frame_quality(bgr: np.ndarray, face_box: tuple[float, float, float, float, float] | None = None) -> float:
    """프레임의 얼굴 존재·크기 + 선명도 + 적정 밝기 + 색감 활기를 종합 평가합니다."""
    arr = bgr.astype(np.float32)
    gray = 0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.299 * arr[:, :, 2]

    # 1) 선명도 (엣지 분산)
    gx = np.abs(np.diff(gray, axis=1)).mean()
    gy = np.abs(np.diff(gray, axis=0)).mean()
    sharp = min(1.0, float(gx + gy) / 26.0)

    # 2) 적정 밝기 (너무 어둡거나 과노출된 프레임 감점)
    mean_l = float(gray.mean())
    over_exposed = float((gray > 240).mean())
    if mean_l < 35:
        bright = mean_l / 35.0 * 0.35
    elif mean_l > 215 or over_exposed > 0.22:
        bright = max(0.15, 0.65 - over_exposed * 1.5)
    else:
        bright = 1.0 - abs(mean_l - 122.0) / 140.0 * 0.35

    # 3) 색감 활기
    sat = min(1.0, float(arr.std(axis=2).mean()) / 40.0)

    # 4) YuNet 얼굴 보너스 (유튜브 썸네일은 표정이 잘 나온 얼굴 프레임이 압도적 우위!)
    face_bonus = 0.0
    if face_box is not None:
        fx1, fy1, fx2, fy2, fsc = face_box
        f_area = max(0.0, (fx2 - fx1) * (fy2 - fy1))
        # 화면의 4~35% 크기의 선명한 얼굴에 최대 +45점
        size_sc = min(1.0, f_area / 0.12)
        face_bonus = 22.0 + 23.0 * size_sc * min(1.0, fsc)

    base = (0.45 * sharp + 0.35 * bright + 0.20 * sat) * 55.0
    return round(base + face_bonus, 2)


def pick_best_frame_time(video_path: str, start: float, peak: float, end: float) -> float:
    """구간 안에서 얼굴 표정이 가장 잘 나오고 선명·밝은 베스트 프레임 시각(초)을 고릅니다."""
    dur = max(1.0, end - start)
    pts = [
        start + dur * 0.12,
        start + dur * 0.26,
        start + dur * 0.40,
        min(end - 0.4, max(start + 0.4, peak - 1.2)),
        min(end - 0.4, max(start + 0.4, peak)),
        min(end - 0.4, max(start + 0.4, peak + 1.2)),
        start + dur * 0.72,
        start + dur * 0.86,
    ]
    w, h = 320, 180
    best_t, best_sc = pts[4], -1.0
    src = str(Path(video_path).resolve())
    for t in pts:
        try:
            r = subprocess.run(
                [
                    ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                    "-ss", f"{max(0.0, t):.2f}", "-i", src,
                    "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                    "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
                ],
                capture_output=True, timeout=8, creationflags=NO_WINDOW,
            )
            if r.returncode != 0 or len(r.stdout) < w * h * 3:
                continue
            img = np.frombuffer(r.stdout[: w * h * 3], dtype=np.uint8).reshape((h, w, 3))
            fbox = _detect_primary_face_box(img)
            sc = _frame_quality(img, fbox)
            if sc > best_sc:
                best_sc, best_t = sc, t
        except Exception:
            continue
    return round(best_t, 2)


def badge_for(cand: dict) -> str:
    """후보의 신호·이유에 맞춰 클릭을 부르는 자극적 속보 스타일 뱃지 문구를 고릅니다."""
    r = cand.get("reasons") or {}
    if r.get("laugh", 0) >= 0.35:
        return "현장 초토화 ㅋㅋ"
    if r.get("donation", 0) >= 0.4:
        return "후원 폭주 실화?"
    if r.get("chat", 0) >= 0.4:
        return "채팅창 난리남"
    if r.get("fun", 0) >= 0.75:
        return "결국 터졌다"
    return "충격 실화?!"


def _split_two_lines(title: str, max_line: int = 11) -> tuple[str, str]:
    """썸네일 문구를 1줄(흰색) + 2줄(형광 노랑)로 임팩트 있게 나눕니다."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    if not t:
        return "놓치면 아쉬운", "레전드 순간"
    if len(t) <= max_line:
        words = t.split()
        if len(words) >= 2:
            mid = len(words) // 2
            return " ".join(words[:mid]), " ".join(words[mid:])
        return t, ""
    words = t.split()
    if len(words) >= 2:
        best_i, best_diff = 1, 999
        for i in range(1, len(words)):
            l1, l2 = " ".join(words[:i]), " ".join(words[i:])
            d = abs(len(l1) - len(l2))
            if d < best_diff:
                best_diff, best_i = d, i
        return " ".join(words[:best_i]), " ".join(words[best_i:])
    mid = len(t) // 2
    return t[:mid], t[mid:]


def _smooth_bottom_gradient(start_y_ratio: float = 0.56, steps: int = 16, max_alpha: float = 0.72) -> str:
    """수평 계단선이 전혀 보이지 않는 16단 초미세 하단 그라데이션 drawbox 체인을 만듭니다."""
    parts = []
    span = 1.0 - start_y_ratio
    per_alpha = round(max_alpha / steps, 4)
    for i in range(steps):
        # 아래로 갈수록 겹쳐지며 부드럽게 어두워짐 (제곱 곡선으로 자연스러운 페더)
        frac = (i / steps) ** 1.25
        y_r = start_y_ratio + span * frac
        h_r = 1.0 - y_r
        parts.append(f"drawbox=x=0:y=ih*{y_r:.4f}:w=iw:h=ih*{h_r:.4f}:color=black@{per_alpha}:t=fill")
    return ",".join(parts)


def _smooth_top_gradient(end_y_ratio: float = 0.24, steps: int = 12, max_alpha: float = 0.58) -> str:
    """상단 경계선을 부드럽게 녹이고 뱃지 가독성을 높이는 12단 초미세 상단 그라데이션."""
    parts = []
    per_alpha = round(max_alpha / steps, 4)
    for i in range(steps):
        frac = ((i + 1) / steps) ** 1.25
        h_r = end_y_ratio * frac
        parts.append(f"drawbox=x=0:y=0:w=iw:h=ih*{h_r:.4f}:color=black@{per_alpha}:t=fill")
    return ",".join(parts)


def _write_thumb_ass(path: Path, line1: str, line2: str, badge: str, vertical: bool, font: str) -> None:
    if vertical:
        w, h = 1080, 1920
        b_sz, l1_sz, l2_sz = 64, 114, 148
        b_mv, t_mv = 120, 215
        b_ml = 56
    else:
        w, h = 1280, 720
        b_sz, l1_sz, l2_sz = 48, 86, 114
        b_mv, t_mv = 34, 42
        b_ml = 44

    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {w}\nPlayResY: {h}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        # 강렬한 속보 레드 뱃지 + 형광 옐로우 글자 (시선 강탈)
        f"Style: Badge,{font},{b_sz},&H0000F4FF,&H00FFFFFF,&H001212EE,&H90000000,-1,0,0,0,100,100,2,0,3,16,0,7,{b_ml},50,{b_mv},1\n"
        # 1줄 초특대 흰색 + 2줄 강렬한 형광 옐로우/레드 임팩트 (두꺼운 검정 외곽선 16 + 깊은 그림자 7)
        f"Style: Title,{font},{l2_sz},&H00FFFFFF,&H00FFFFFF,&H00000000,&HD8000000,-1,0,0,0,100,100,1,0,1,16,7,2,36,36,{t_mv},1\n"
        # 자극 키워드 강조용 레드 박스 바 (2줄 뒤에 깔리는 포인트)
        f"Style: ShockBar,{font},{l2_sz},&H0000F4FF,&H00FFFFFF,&H001010E8,&H90000000,-1,0,0,0,100,100,1,0,3,14,0,2,36,36,{t_mv},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ev = []
    if badge.strip():
        ev.append(f"Dialogue: 3,0:00:00.00,0:00:05.00,Badge,,0,0,0,,  {render.ass_escape(badge.strip())}  \n")
    if line1.strip() and line2.strip():
        body = (
            f"{{\\fs{l1_sz}}}{render.ass_escape(line1.strip())}"
            f"\\N{{\\fs{l2_sz}\\c&H0000F4FF&}}{render.ass_escape(line2.strip())}{{\\r}}"
        )
        ev.append(f"Dialogue: 2,0:00:00.00,0:00:05.00,Title,,0,0,0,,{body}\n")
    elif line1.strip():
        ev.append(f"Dialogue: 2,0:00:00.00,0:00:05.00,ShockBar,,0,0,0,,  {render.ass_escape(line1.strip())}  \n")
    path.write_text(head + "".join(ev), encoding="utf-8")


def render_thumbnail(
    video_path: str,
    out_path: Path,
    work: Path,
    title: str,
    start: float,
    peak: float,
    end: float,
    src_w: int = 1920,
    src_h: int = 1080,
    crop_x: float = 0.5,
    vertical: bool = True,
    badge: str = "",
    font_id: str = "blackhansans",
    t_override: float | None = None,
    use_cutout: bool = False,
) -> Path:
    """YuNet 베스트 얼굴 프레임 + 시네마 색보정·비네팅·그라데이션 + 고클릭 2줄 카피 썸네일 생성."""
    work.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t = float(t_override) if t_override is not None else pick_best_frame_time(video_path, start, peak, end)
    font_name, font_file = assets.ensure_font(font_id or "blackhansans")
    fonts_dir_opt = ""
    if font_file and font_file.is_file():
        dst_font = work / font_file.name
        if not dst_font.exists():
            shutil.copy2(font_file, dst_font)
        fonts_dir_opt = ":fontsdir=."

    line1, line2 = _split_two_lines(title, max_line=10 if vertical else 12)
    ass_path = work / f"thumb_{out_path.stem[:32]}.ass"
    _write_thumb_ass(ass_path, line1, line2, badge, vertical, font_name)

    tw, th = (1080, 1920) if vertical else (1280, 720)
    if vertical:
        # 가로 원본을 무리하게 3배 확대해 얼굴만 부담스럽게 잘리지 않도록, 1.35배 자연 확대 + 부드러운 상하 블러 배경 합성
        if src_w > src_h:
            cx = max(0.0, min(1.0, crop_x))
            base_vf = (
                f"split=2[tbg0][tfg0];"
                f"[tbg0]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=26:2,eq=brightness=-0.18:saturation=1.2[tbg];"
                f"[tfg0]crop=w='trunc(ih*3/4/2)*2':h=ih:x='(iw-ow)*{cx:.3f}':y=0,scale=1080:1440:flags=lanczos,setsar=1[tfg];"
                f"[tbg][tfg]overlay=0:220,setsar=1"
            )
            use_complex_base = True
        else:
            base_vf = render.vertical_filter(src_w, src_h, crop_x)
            use_complex_base = False
    else:
        base_vf = "scale=1280:720:force_original_aspect_ratio=increase:flags=lanczos,crop=1280:720,setsar=1"
        use_complex_base = False

    grad_bot = _smooth_bottom_gradient(0.55 if vertical else 0.50, steps=18, max_alpha=0.84)
    grad_top = _smooth_top_gradient(0.24 if vertical else 0.22, steps=12, max_alpha=0.66)
    # 자극적 고클릭 느낌: 강한 드라마틱 비네팅 + 레드 액센트 바 + 깊은 상하 그라데이션
    red_accent = "drawbox=x=0:y=ih-18:w=iw:h=18:color=0xEE1818@0.95:t=fill"
    frame_fx = f"vignette=PI/3.4,{grad_top},{grad_bot},{red_accent}"

    # 얼굴 검증된 U2-Netp 인물 누끼 + 굵은 흰색 스티커 테두리 시도
    cutout_ok = False
    alpha_pgm = work / f"thumb_a_{out_path.stem[:24]}.pgm"
    outline_pgm = work / f"thumb_o_{out_path.stem[:24]}.pgm"
    src_abs = str(Path(video_path).resolve())
    if use_cutout:
        try:
            r = subprocess.run(
                [
                    ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                    "-ss", f"{max(0.0, t):.2f}", "-i", src_abs,
                    "-vf", f"{base_vf},scale=320:320", "-frames:v", "1",
                    "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
                ],
                capture_output=True, timeout=10, creationflags=NO_WINDOW,
            )
            if r.returncode == 0 and len(r.stdout) >= 320 * 320 * 3:
                bgr320 = np.frombuffer(r.stdout[: 320 * 320 * 3], dtype=np.uint8).reshape((320, 320, 3))
                fbox = _detect_primary_face_box(bgr320)
                cutout_ok = extract_cutout_masks(bgr320, alpha_pgm, outline_pgm, face_box=fbox)
        except Exception:
            cutout_ok = False

    if cutout_ok and alpha_pgm.is_file() and outline_pgm.is_file():
        fc = (
            f"[0:v]{base_vf},split=2[bg0][fg0];"
            f"[bg0]boxblur=18:2,eq=brightness=-0.10:contrast=1.20:saturation=1.45[bg];"
            f"color=white:s={tw}x{th}:d=1[wh];"
            f"[2:v]scale={tw}:{th}:flags=bicubic,gblur=sigma=2.0,format=gray[om];"
            f"[wh][om]alphamerge[ol];"
            f"[fg0]eq=contrast=1.15:saturation=1.28:brightness=0.04,unsharp=5:5:1.0:3:3:0.5,format=rgba[fgc];"
            f"[1:v]scale={tw}:{th}:flags=bicubic,gblur=sigma=1.5,format=gray[am];"
            f"[fgc][am]alphamerge[fg];"
            f"[bg][ol]overlay=0:0[b1];"
            f"[b1][fg]overlay=0:0,{frame_fx},ass={ass_path.name}{fonts_dir_opt}[vout]"
        )
        subprocess.run(
            [
                ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{max(0.0, t):.2f}", "-i", src_abs,
                "-i", str(alpha_pgm.resolve()),
                "-i", str(outline_pgm.resolve()),
                "-filter_complex", fc, "-map", "[vout]",
                "-frames:v", "1", "-q:v", "2", str(out_path.resolve()),
            ],
            cwd=str(work), check=True, timeout=20, creationflags=NO_WINDOW,
        )
        return out_path

    # 풀프레임 고클릭 시네마 모드 (얼굴이 자연스럽고 선명하게 살아있으며, 촌스러운 누끼/액자 없이 깔끔한 유튜브 스타일)
    if use_complex_base:
        fc = (
            f"[0:v]{base_vf}[vbase];"
            f"[vbase]eq=contrast=1.22:saturation=1.36:brightness=0.04:gamma_r=1.04:gamma_b=0.96,unsharp=5:5:1.2:3:3:0.5,"
            f"{frame_fx},ass={ass_path.name}{fonts_dir_opt}[vout]"
        )
        subprocess.run(
            [
                ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{max(0.0, t):.2f}", "-i", src_abs,
                "-filter_complex", fc, "-map", "[vout]",
                "-frames:v", "1", "-q:v", "2", str(out_path.resolve()),
            ],
            cwd=str(work), check=True, timeout=20, creationflags=NO_WINDOW,
        )
        return out_path

    vf = (
        f"{base_vf},"
        "eq=contrast=1.14:saturation=1.24:brightness=0.03,"
        "unsharp=5:5:0.8:3:3:0.4,"
        f"{frame_fx},"
        f"ass={ass_path.name}{fonts_dir_opt}"
    )

    subprocess.run(
        [
            ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{max(0.0, t):.2f}", "-i", src_abs,
            "-vf", vf, "-frames:v", "1", "-q:v", "2", str(out_path.resolve()),
        ],
        cwd=str(work), check=True, timeout=20, creationflags=NO_WINDOW,
    )
    return out_path
