"""공통 관심사(AOP) — 로깅, 시간 재기, 재시도, 오류를 사람이 읽을 말로 바꾸기.

단계(stage) 함수는 이 데코레이터만 붙이면 됩니다. 단계 안에는 "하는 일" 만 남깁니다.

    @stage("소리 분석")
    def analyze_audio(ctx): ...

- 시작·끝·걸린 시간이 logs/unicut.log 에 남습니다
- 실패하면 UnicutError 로 감싸서, 화면에 "어느 단계에서 / 무엇이 / 어떻게 고치나" 를 보여줍니다
- retries 를 주면 그 횟수만큼 다시 해봅니다 (ffmpeg 가 파일을 못 잡는 일시적인 경우 등)
"""
from __future__ import annotations

import functools
import logging
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import LOG_DIR

LOG_DIR.mkdir(parents=True, exist_ok=True)

log = logging.getLogger("unicut")
if not log.handlers:
    log.setLevel(logging.INFO)
    fh = RotatingFileHandler(LOG_DIR / "unicut.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("  %(message)s"))
    log.addHandler(sh)


class UnicutError(Exception):
    """화면에 그대로 보여줄 오류. what = 무엇이, fix = 어떻게 고치나."""

    def __init__(self, what: str, fix: str = "", stage_name: str = ""):
        super().__init__(what)
        self.what = what
        self.fix = fix
        self.stage_name = stage_name

    def to_dict(self) -> dict:
        return {"stage": self.stage_name, "what": self.what, "fix": self.fix}


class Cancelled(Exception):
    """사용자가 작업을 멈춤."""


def stage(name: str, retries: int = 0, retry_wait: float = 2.0):
    """단계 함수에 붙이는 데코레이터."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            attempt = 0
            while True:
                t0 = time.time()
                log.info("[%s] 시작%s", name, f" (다시 {attempt}번째)" if attempt else "")
                try:
                    out = fn(*args, **kwargs)
                    log.info("[%s] 끝 — %.1f초", name, time.time() - t0)
                    return out
                except Cancelled:
                    log.info("[%s] 멈춤", name)
                    raise
                except UnicutError as e:
                    e.stage_name = e.stage_name or name
                    log.error("[%s] 실패: %s / %s", name, e.what, e.fix)
                    raise
                except Exception as e:  # 예상 못 한 오류도 감추지 않고 화면까지 올립니다
                    log.error("[%s] 오류\n%s", name, traceback.format_exc())
                    if attempt < retries:
                        attempt += 1
                        time.sleep(retry_wait)
                        continue
                    raise UnicutError(
                        f"{name} 중에 예상 못 한 오류가 났습니다: {e}",
                        "logs\\unicut.log 파일을 열어 마지막 부분을 보여주세요.",
                        name,
                    ) from e

        return wrapper

    return deco


def safe_api(fn):
    """API 핸들러용 — 오류를 {ok:false, error:{...}} 로 바꿔 돌려줍니다."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except UnicutError as e:
            return {"ok": False, "error": e.to_dict()}
        except Exception as e:
            log.error("API 오류 %s\n%s", fn.__name__, traceback.format_exc())
            return {"ok": False, "error": {"stage": "", "what": str(e), "fix": "logs\\unicut.log 를 확인해주세요."}}

    return wrapper


def file_must_exist(path: str | Path, label: str) -> Path:
    p = Path(path)
    if not p.exists():
        raise UnicutError(f"{label} 파일을 찾지 못했습니다: {p}", "파일이 옮겨지거나 이름이 바뀌지 않았는지 확인해주세요.")
    return p
