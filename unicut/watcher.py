"""폴더 감시 — 정해둔 폴더에 새 영상이 생기면 프로젝트를 만들고 분석을 대기열에 넣습니다.

킥 다운로더가 받는 폴더(예: D:\\다운로드\\킥다운로더\\영상)를 걸어두면,
받기만 해두고 자러 가도 아침에 후보가 준비돼 있습니다.

- 켠 뒤에 생긴 파일만 봅니다 (예전 영상이 한꺼번에 쏟아지지 않게)
- 크기가 30초 동안 그대로인 파일만 (아직 받는 중인 파일을 건드리지 않게)
- 이미 프로젝트가 있는 파일은 건너뜀
"""
from __future__ import annotations

import threading
from pathlib import Path

from . import db
from .aspects import log

VIDEO_EXT = {".mp4", ".mkv", ".ts", ".mov", ".flv", ".webm"}
INTERVAL = 30
_thread: threading.Thread | None = None
_stop = threading.Event()
_sizes: dict[str, int] = {}


def scan_once() -> list[int]:
    """한 번 둘러보고 새로 만든 프로젝트 번호들을 돌려줍니다."""
    conf = db.get_setting("watch", {}) or {}
    if not conf.get("on") or not conf.get("dir"):
        _sizes.clear()
        return []
    folder = Path(conf["dir"])
    if not folder.is_dir():
        return []
    since = float(conf.get("since") or 0)
    made = []
    seen_now = set()
    for f in folder.iterdir():
        if not f.is_file() or f.suffix.lower() not in VIDEO_EXT or f.name.endswith(".part"):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        if st.st_mtime < since:
            continue
        key = str(f.resolve())
        seen_now.add(key)
        if _sizes.get(key) != st.st_size:  # 아직 커지는 중
            _sizes[key] = st.st_size
            continue
        if db.project_by_video(key):
            continue
        pid = db.create_project(name=f.stem[:60], video_path=key, keywords=conf.get("keywords", ""))
        db.enqueue(pid, "analyze", {"speech_mode": conf.get("speech_mode", "auto")})
        log.info("폴더 감시: 새 영상 %s → 프로젝트 %s", f.name, pid)
        made.append(pid)
    for k in list(_sizes):
        if k not in seen_now:
            _sizes.pop(k, None)
    return made


def loop():
    while not _stop.is_set():
        try:
            scan_once()
        except Exception as e:  # 감시가 죽어도 프로그램은 계속 돕니다. 기록은 남깁니다
            log.error("폴더 감시 오류: %s", e)
        _stop.wait(INTERVAL)


def start():
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=loop, name="unicut-watch", daemon=True)
    _thread.start()
