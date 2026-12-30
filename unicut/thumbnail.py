"""유튜브 · 쇼츠 썸네일 자동 생성기 (외부 이미지 라이브러리 없이 ffmpeg + ASS + numpy 로 0.4초 완성).

기능
  1) 구간 내 5개 후보 시각 중 선명도(엣지 분산) + 적정 밝기 + 색감 활기가 가장 높은 베스트 프레임 자동 선택
  2) 꽉 찬 화면 크롭 + 썸네일 전용 색감/선명도 보정 + 상하단 반투명 어두운 밴드(가독성)
  3) 무료 한글 폰트(Black Han Sans / Do Hyeon 등)로 2줄 포인트 카피(1줄 흰색 + 2줄 형광 노랑) + 빨강 뱃지 합성
  4) 세로 쇼츠(1080x1920) · 가로 유튜브(1280x720) 모두 지원
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

from . import assets, render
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
        req = urllib.request.Request(U2NETP_URL, headers={"User-Agent": "unicut/0.9.0"})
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


def extract_cutout_masks(
    bgr_320: np.ndarray,
    alpha_path: Path,
    outline_path: Path,
    session=None,
    outline_radius: int = 5,
) -> bool:
    """320x320 BGR 이미지에서 U2-Netp 로 인물 누끼 마스크와 굵은 흰색 스티커 테두리 마스크를 생성합니다."""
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
        # 부드러운 경계 (0.35~0.65 램프)
        alpha = np.clip((norm - 0.35) / 0.30, 0.0, 1.0)
        ratio = float((alpha >= 0.5).mean())
        # 인물이 너무 작거나(6% 미만) 화면 전체가 다 잡힌 경우(86% 초과)는 누끼 생략
        if ratio < 0.06 or ratio > 0.86:
            return False
        dilated = _dilate_2d((alpha >= 0.5).astype(np.float32), outline_radius)
        outline = np.clip(dilated - alpha * 0.85, 0.0, 1.0)
        _write_pgm(alpha_path, (alpha * 255).astype(np.uint8))
        _write_pgm(outline_path, (outline * 255).astype(np.uint8))
        return True
    except Exception as e:
        log.info("인물 누끼 마스크 생성 건너뜀: %s", e)
        return False


def _frame_quality(bgr: np.ndarray) -> float:
    """프레임의 선명도·적정 밝기·채도 활기를 0~100 점수로 평가합니다 (어둡고 흔들린 프레임 배제)."""
    arr = bgr.astype(np.float32)
    gray = 0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.299 * arr[:, :, 2]
    # 1) 선명도 (수평·수직 그래디언트 분산)
    gx = np.abs(np.diff(gray, axis=1)).mean()
    gy = np.abs(np.diff(gray, axis=0)).mean()
    sharp = min(1.0, float(gx + gy) / 28.0)

    # 2) 적정 밝기 (너무 어두운 35 미만이나 하얗게 탄 225 초과는 감점)
    mean_l = float(gray.mean())
    if mean_l < 35:
        bright = mean_l / 35.0 * 0.4
    elif mean_l > 225:
        bright = max(0.2, (255.0 - mean_l) / 30.0)
    else:
        bright = 1.0 - abs(mean_l - 125.0) / 140.0 * 0.35

    # 3) 색감 활기 (채널 간 편차)
    sat = min(1.0, float(arr.std(axis=2).mean()) / 42.0)
    return round((0.50 * sharp + 0.35 * bright + 0.15 * sat) * 100.0, 2)


def pick_best_frame_time(video_path: str, start: float, peak: float, end: float) -> float:
    """구간 안에서 가장 선명하고 밝은 베스트 프레임 시각(초)을 고릅니다."""
    dur = max(1.0, end - start)
    pts = [
        start + dur * 0.18,
        max(start + 0.5, peak - 1.5),
        min(end - 0.5, max(start + 0.5, peak)),
        min(end - 0.5, peak + 1.5),
        start + dur * 0.80,
    ]
    w, h = 320, 180
    best_t, best_sc = pts[2], -1.0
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
            sc = _frame_quality(img)
            if sc > best_sc:
                best_sc, best_t = sc, t
        except Exception:
            continue
    return round(best_t, 2)


def badge_for(cand: dict) -> str:
    """후보의 신호·이유에 맞춰 썸네일 상단 충격/리액션 뱃지 문구를 고릅니다."""
    r = cand.get("reasons") or {}
    if r.get("laugh", 0) >= 0.35:
        return "웃음 폭발"
    if r.get("donation", 0) >= 0.4:
        return "후원 터짐"
    if r.get("chat", 0) >= 0.4:
        return "채팅창 난리"
    if r.get("fun", 0) >= 0.75:
        return "충격 반전"
    return "하이라이트"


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


def _write_thumb_ass(path: Path, line1: str, line2: str, badge: str, vertical: bool, font: str) -> None:
    if vertical:
        w, h = 1080, 1920
        b_sz, t_sz = 64, 122
        b_mv, t_mv = 240, 290
    else:
        w, h = 1280, 720
        b_sz, t_sz = 46, 92
        b_mv, t_mv = 46, 56

    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {w}\nPlayResY: {h}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        f"Style: Badge,{font},{b_sz},&H00FFFFFF,&H00FFFFFF,&H002222E5,&H80000000,-1,0,0,0,100,100,2,0,3,14,0,8,50,50,{b_mv},1\n"
        f"Style: Title,{font},{t_sz},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,11,4,2,50,50,{t_mv},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ev = []
    if badge.strip():
        ev.append(f"Dialogue: 2,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{render.ass_escape(badge.strip())}\n")
    if line1.strip() and line2.strip():
        # 단일 Dialogue + \N 으로 묶어 1줄(흰색) → 2줄(형광 노랑) 순서가 절대 뒤바뀌지 않게 고정
        body = f"{render.ass_escape(line1.strip())}\\N{{\\c&H0000EAFF&}}{render.ass_escape(line2.strip())}{{\\r}}"
        ev.append(f"Dialogue: 2,0:00:00.00,0:00:05.00,Title,,0,0,0,,{body}\n")
    elif line1.strip():
        ev.append(f"Dialogue: 2,0:00:00.00,0:00:05.00,Title,,0,0,0,,{{\\c&H0000EAFF&}}{render.ass_escape(line1.strip())}{{\\r}}\n")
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
    use_cutout: bool = True,
) -> Path:
    """베스트 프레임 + U2-Netp 인물 누끼/흰 테두리 스티커 + 2줄 포인트 카피 + 뱃지로 썸네일(.jpg)을 생성합니다."""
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

    line1, line2 = _split_two_lines(title, max_line=11 if vertical else 13)
    ass_path = work / f"thumb_{out_path.stem[:32]}.ass"
    _write_thumb_ass(ass_path, line1, line2, badge, vertical, font_name)

    tw, th = (1080, 1920) if vertical else (1280, 720)
    if vertical:
        base_vf = render.vertical_filter(src_w, src_h, crop_x)
        band = (
            "drawbox=x=0:y=ih*0.58:w=iw:h=ih*0.42:color=black@0.18:t=fill,"
            "drawbox=x=0:y=ih*0.68:w=iw:h=ih*0.32:color=black@0.22:t=fill,"
            "drawbox=x=0:y=ih*0.78:w=iw:h=ih*0.22:color=black@0.26:t=fill"
        )
    else:
        base_vf = "scale=1280:720:force_original_aspect_ratio=increase:flags=lanczos,crop=1280:720,setsar=1"
        band = (
            "drawbox=x=0:y=ih*0.52:w=iw:h=ih*0.48:color=black@0.18:t=fill,"
            "drawbox=x=0:y=ih*0.64:w=iw:h=ih*0.36:color=black@0.22:t=fill,"
            "drawbox=x=0:y=ih*0.76:w=iw:h=ih*0.24:color=black@0.26:t=fill"
        )

    # U2-Netp 인물 누끼 + 굵은 흰색 스티커 테두리 + 배경 아웃포커싱 시도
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
                cutout_ok = extract_cutout_masks(bgr320, alpha_pgm, outline_pgm)
        except Exception:
            cutout_ok = False

    if cutout_ok and alpha_pgm.is_file() and outline_pgm.is_file():
        fc = (
            f"[0:v]{base_vf},split=2[bg0][fg0];"
            f"[bg0]boxblur=16:2,eq=brightness=-0.12:contrast=1.15:saturation=1.35[bg];"
            f"color=white:s={tw}x{th}:d=1[wh];"
            f"[2:v]scale={tw}:{th}:flags=bicubic,gblur=sigma=2.0,format=gray[om];"
            f"[wh][om]alphamerge[ol];"
            f"[fg0]eq=contrast=1.12:saturation=1.22:brightness=0.04,unsharp=5:5:0.9:3:3:0.4,format=rgba[fgc];"
            f"[1:v]scale={tw}:{th}:flags=bicubic,gblur=sigma=1.5,format=gray[am];"
            f"[fgc][am]alphamerge[fg];"
            f"[bg][ol]overlay=0:0[b1];"
            f"[b1][fg]overlay=0:0,{band},ass={ass_path.name}{fonts_dir_opt}[vout]"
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

    vf = (
        f"{base_vf},"
        "eq=contrast=1.12:saturation=1.26:brightness=0.03,"
        "unsharp=5:5:0.8:3:3:0.4,"
        f"{band},"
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
