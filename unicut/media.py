"""ffmpeg / ffprobe 부르기. 진행률을 읽고, 멈추라고 하면 바로 끕니다."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Callable

from .aspects import Cancelled, UnicutError, log
from .hardware import NO_WINDOW, ffmpeg_path, ffprobe_path


def probe(path: str | Path) -> dict:
    r = subprocess.run([ffprobe_path(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise UnicutError("영상 파일을 읽지 못했습니다.", "파일이 깨지지 않았는지, 다운로드가 끝났는지 확인해주세요. " + r.stderr[-300:])
    info = json.loads(r.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise UnicutError("영상 화면이 없는 파일입니다.", "다시보기 영상 파일(mp4, mkv, ts)을 골라주세요.")
    if not a:
        raise UnicutError("소리가 없는 영상입니다.", "소리가 있어야 말 내용과 웃음을 찾을 수 있습니다.")
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(sd["rotation"]))
    if rot in (90, 270):  # 휴대폰 영상은 돌려서 저장된 경우가 있습니다
        w, h = h, w
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    if dur <= 0:
        raise UnicutError("영상 길이를 알 수 없습니다.", "다운로드가 중간에 끊긴 파일일 수 있습니다.")
    fmt = info.get("format", {}).get("format_name", "")
    return {"duration": dur, "width": w, "height": h, "vcodec": v.get("codec_name", ""),
            "acodec": a.get("codec_name", ""), "format": fmt}


def browser_can_play(info: dict) -> bool:
    """브라우저가 원본을 바로 틀 수 있나. 못 틀면(ts, mkv, HEVC, 4K 등) 가벼운 미리보기 영상을 따로 만듭니다."""
    container_ok = any(x in info.get("format", "") for x in ("mp4", "mov"))
    return (container_ok and info.get("vcodec") == "h264" and info.get("acodec") in ("aac", "mp3")
            and max(info.get("width", 0), info.get("height", 0)) <= 1920)


def run_ffmpeg(args: list[str], duration: float, on_progress: Callable[[float], None] | None = None,
               should_stop: Callable[[], bool] | None = None, cwd: str | Path | None = None, what: str = "영상 처리") -> None:
    """ffmpeg 를 돌리며 진행률(0~1)을 알립니다. should_stop() 이 True 면 끄고 Cancelled 를 던집니다."""
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-nostats", "-progress", "pipe:1", *args]
    log.info("ffmpeg %s", " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", cwd=cwd, creationflags=NO_WINDOW)
    try:
        for line in p.stdout:  # type: ignore[union-attr]
            if should_stop and should_stop():
                p.kill()
                raise Cancelled()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    t = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if on_progress and duration > 0:
                    on_progress(max(0.0, min(1.0, t / duration)))
        err = p.stderr.read() if p.stderr else ""  # type: ignore[union-attr]
        code = p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if code != 0:
        raise UnicutError(f"{what}에 실패했습니다.", hint(err))


def hint(err: str) -> str:
    """ffmpeg 오류 중 자주 나는 것만 한국어로."""
    e = err.lower()
    if "no space left" in e:
        return "디스크 공간이 부족합니다. 결과물 폴더가 있는 드라이브를 비워주세요."
    if "permission denied" in e:
        return "파일을 쓸 권한이 없습니다. 같은 이름의 영상이 다른 프로그램에서 열려 있지 않은지 확인해주세요."
    if "nvenc" in e or "cuda" in e:
        return "그래픽카드 인코더가 실패했습니다. 설정에서 인코더를 'CPU' 로 바꿔 다시 해보세요."
    if "qsv" in e or "amf" in e:
        return "그래픽 인코더가 실패했습니다. 설정에서 인코더를 'CPU' 로 바꿔 다시 해보세요."
    if "fontconfig" in e or "font" in e and "ass" in e:
        return "자막 글꼴을 찾지 못했습니다. 설정의 자막 글꼴을 PC 에 있는 글꼴로 바꿔주세요."
    return "자세한 내용: " + err.strip()[-400:]
