"""영상 만들기 — 세로 쇼츠(자막 포함)와 가로 하이라이트 모음.

세로 쇼츠
  - 원본이 가로면 9:16 으로 자릅니다. 어디를 자를지는 후보마다 정할 수 있습니다 (crop_x: 0 왼쪽 ~ 1 오른쪽)
  - 원본이 이미 세로(휴대폰 방송)면 자르지 않고 1080x1920 에 맞춥니다
  - 자막은 captions.lines_for 가 만든 줄 (사람이 고친 것 우선), 화면 아래 1/3 쯤에 크게
  - 소리는 -14 LUFS 로 맞추고, 자막은 같은 이름의 .srt 로도 저장
하이라이트 모음
  - 고른 구간을 시간 순서대로 1920x1080 조각으로 만든 뒤 이어 붙입니다 (조각 → 잇기, 두 단계로 나눔)
  - 조각마다 앞뒤 0.4초 페이드
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from .captions import relative, write_srt
from .hardware import Profile, encoder_args
from .media import run_ffmpeg

# 쇼츠·릴스·유튜브가 쓰는 기준 음량(-14 LUFS). 방송마다 들쭉날쭉한 소리를 맞춥니다
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"

FONT = "Malgun Gothic" if os.name == "nt" else "Noto Sans CJK KR"


# ---------- 자막 ----------
def ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_escape(s: str) -> str:
    return s.replace("\\", "＼").replace("{", "(").replace("}", ")").replace("\n", " ")


def write_ass(path: Path, lines: list[tuple[float, float, str]], vertical: bool, font: str = FONT) -> None:
    if vertical:
        w, h, size, margin_v, outline = 1080, 1920, 92, 520, 7
    else:
        w, h, size, margin_v, outline = 1920, 1080, 58, 70, 4
    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {w}\nPlayResY: {h}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        f"Style: Main,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,{outline},1,2,60,60,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    body = "".join(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Main,,0,0,0,,{ass_escape(t)}\n" for s, e, t in lines if e > s)
    path.write_text(head + body, encoding="utf-8")


# ---------- 화면 맞추기 ----------
def vertical_filter(src_w: int, src_h: int, crop_x: float) -> str:
    if src_w > src_h:  # 가로 원본 → 9:16 으로 잘라내기
        cx = max(0.0, min(1.0, crop_x))
        return f"crop=w='trunc(ih*9/16/2)*2':h=ih:x='(iw-ow)*{cx:.3f}':y=0,scale=1080:1920:flags=lanczos,setsar=1"
    return ("scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def horizontal_filter() -> str:
    return ("scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', " ", s).strip()
    return re.sub(r"\s+", " ", s)[:60] or "unicut"


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}h{t % 3600 // 60:02d}m{t % 60:02d}s" if t >= 3600 else f"{t // 60:02d}m{t % 60:02d}s"


# ---------- 만들기 ----------
def render_short(src: str, cand: dict, lines: list[dict], src_w: int, src_h: int, out_path: Path, work: Path,
                 profile: Profile, subtitles: bool, on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    a, b = float(cand["start"]), float(cand["end"])
    dur = b - a
    rel = relative(lines, a)
    vf = vertical_filter(src_w, src_h, float(cand.get("crop_x", 0.5)))
    if subtitles and rel:
        ass = work / f"short_{cand['id']}.ass"
        write_ass(ass, rel, vertical=True)
        vf += f",ass={ass.name}"  # 윈도우 경로(D:\\...)는 필터 안에서 깨지므로, 작업 폴더에서 파일 이름만 씁니다
    fade = f",fade=t=in:st=0:d=0.25,fade=t=out:st={max(0, dur - 0.35):.2f}:d=0.35"
    af = f"{LOUDNORM},afade=t=in:st=0:d=0.25,afade=t=out:st={max(0, dur - 0.35):.2f}:d=0.35"
    run_ffmpeg(["-ss", f"{a:.2f}", "-t", f"{dur:.2f}", "-i", str(Path(src).resolve()),
                "-vf", vf + fade, "-af", af, "-r", "30",
                *encoder_args(profile.encoder), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", str(out_path.resolve())],
               dur, on_progress, should_stop, cwd=work, what="쇼츠 만들기")
    if rel:
        write_srt(out_path.with_suffix(".srt"), rel)


def render_part(src: str, cand: dict, lines: list[dict], out_path: Path, work: Path, profile: Profile, subtitles: bool,
                on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    a, b = float(cand["start"]), float(cand["end"])
    dur = b - a
    rel = relative(lines, a)
    vf = horizontal_filter()
    if subtitles and rel:
        ass = work / f"part_{cand['id']}.ass"
        write_ass(ass, rel, vertical=False)
        vf += f",ass={ass.name}"
    vf += f",fade=t=in:st=0:d=0.4,fade=t=out:st={max(0, dur - 0.4):.2f}:d=0.4"
    af = f"{LOUDNORM},afade=t=in:st=0:d=0.4,afade=t=out:st={max(0, dur - 0.4):.2f}:d=0.4"
    # 조각을 같은 설정으로 만들어야 이어 붙일 때 다시 인코딩하지 않아도 됩니다
    run_ffmpeg(["-ss", f"{a:.2f}", "-t", f"{dur:.2f}", "-i", str(Path(src).resolve()),
                "-vf", vf, "-af", af, "-r", "30", *encoder_args(profile.encoder), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", str(out_path.resolve())],
               dur, on_progress, should_stop, cwd=work, what="하이라이트 조각 만들기")


def concat(parts: list[Path], out_path: Path, work: Path, total: float,
           on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst.resolve()), "-c", "copy", "-movflags", "+faststart",
                str(out_path.resolve())], total, on_progress, should_stop, cwd=work, what="하이라이트 이어 붙이기")


def make_preview(src: str, info: dict, out_path: Path, profile: Profile,
                 on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    """화면에서 돌려볼 가벼운 영상 (짧은 쪽 480픽셀). 원본은 그대로 두고 결과물은 원본으로 만듭니다."""
    vf = "scale=-2:480" if info["width"] >= info["height"] else "scale=480:-2"
    enc = (["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-tune", "fastdecode"]
           if profile.encoder == "libx264" else encoder_args(profile.encoder, "fast"))
    tmp = out_path.with_suffix(".tmp.mp4")
    run_ffmpeg(["-i", str(Path(src).resolve()), "-vf", vf + ",fps=30", *enc, "-pix_fmt", "yuv420p",
                "-g", "60",  # 2초마다 키프레임 → 넘겨볼 때 바로바로
                "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp.resolve())],
               info["duration"], on_progress, should_stop, what="미리보기 영상 만들기")
    tmp.replace(out_path)
