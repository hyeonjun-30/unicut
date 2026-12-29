"""작업 대기열을 하나씩 처리하는 일꾼.

그래픽카드·CPU 를 나눠 쓰면 오히려 느려지므로 한 번에 하나만 돌립니다.
분석을 여러 개 넣어두면 순서대로 처리합니다 (밤새 넣어두고 자도 됨).
"""
from __future__ import annotations

import threading
import time
import traceback

from . import db
from .aspects import log
from .pipeline import run_job

_thread: threading.Thread | None = None
_stop = threading.Event()


def loop():
    log.info("작업 일꾼 시작")
    while not _stop.is_set():
        job = None
        try:
            job = db.claim_next()
            if not job:
                _stop.wait(1.0)
                continue
            log.info("작업 %s 시작 (%s, 프로젝트 %s)", job["id"], job["kind"], job["project_id"])
            run_job(job)
            log.info("작업 %s 끝: %s", job["id"], db.job_status(job["id"]))
        except Exception:
            # 일꾼이 죽으면 대기열 전체가 멈추므로, 여기서 잡고 그 작업만 실패로 둡니다
            log.error("작업 처리 중 오류\n%s", traceback.format_exc())
            if job:
                db.update_job(job["id"], status="failed",
                              error={"stage": "", "what": "예상 못 한 오류가 났습니다.", "fix": "logs\\unicut.log 를 확인해주세요."})
            time.sleep(1)


def start():
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=loop, name="unicut-worker", daemon=True)
    _thread.start()


def stop():
    _stop.set()
