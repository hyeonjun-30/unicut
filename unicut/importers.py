"""채팅·후원 기록 파일 읽기.

어떤 사이트에서 받은 파일이든 "언제" 만 알면 됩니다. 후원은 "얼마" 도 있으면 씁니다.
  - .json  : 목록 [{...}], {"messages":[...]} 같은 묶음, 한 줄에 하나씩(jsonl)
  - .csv   : 첫 줄이 제목 (우니우니 정산 CSV 포함)
  - .txt   : 줄마다 [01:23:45] 또는 2026-12-29 21:03:11 로 시작

시각은 두 가지를 다 받습니다.
  - 영상 처음부터 몇 초    : 125, "02:05", "1:02:05"
  - 실제 시각(날짜·시간)   : "2026-12-29 21:03:11", ISO, 유닉스 시각
    → 이때는 프로젝트의 '방송 시작 시각' 을 빼서 영상 안의 위치로 바꿉니다.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path

from .aspects import UnicutError

# 열 이름은 띄어쓰기·괄호를 빼고 비교합니다 — 우니우니 CSV 의 "일시(KST)", "환산금액(원)" 도 그대로 읽힙니다
TIME_KEYS = ["offset", "video_offset", "offset_seconds", "time", "timestamp", "created_at", "createdAt", "sent_at",
             "paid_at", "date", "datetime", "시각", "시간", "일시", "후원시각", "날짜", "받은시각"]
AMOUNT_KEYS = ["환산금액", "amount", "value", "price", "money", "금액", "후원금액", "후원액", "개수", "수량", "별풍선"]
LIST_KEYS = ["messages", "data", "items", "chats", "donations", "list", "rows"]

HMS = re.compile(r"^\s*\[?(\d{1,2}):(\d{2})(?::(\d{2}))?(?:[.,]\d+)?\]?")
DATETIME = re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?")


def parse_time(v) -> tuple[str, float | datetime] | None:
    """('rel', 초) 또는 ('abs', datetime) 로 바꿉니다. 못 읽으면 None."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        if x > 1e12:
            return "abs", datetime.fromtimestamp(x / 1000)
        if x > 1e9:
            return "abs", datetime.fromtimestamp(x)
        return "rel", x
    s = str(v).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return parse_time(float(s))
    m = DATETIME.search(s)
    if m:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo:
                dt = dt.astimezone().replace(tzinfo=None)  # 이 PC 의 시간대로
            return "abs", dt
        except ValueError:
            y, mo, d, hh, mm, ss = m.groups()
            return "abs", datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0))
    m = HMS.match(s)
    if m:
        a, b, c = m.groups()
        if c is None:
            return "rel", int(a) * 60 + int(b)
        return "rel", int(a) * 3600 + int(b) * 60 + int(c)
    return None


def parse_amount(v) -> float:
    if v is None:
        return 0.0
    s = re.sub(r"[^\d.]", "", str(v))
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def norm_key(k) -> str:
    return re.sub(r"\(.*?\)|\[.*?\]|[\s_\-]", "", str(k)).lower()


def pick(d: dict, keys: list[str]):
    """앞에 있는 이름일수록 먼저. 값이 비어 있으면 다음 이름을 봅니다."""
    normed = {norm_key(k): v for k, v in d.items()}
    for k in keys:
        v = normed.get(norm_key(k))
        if v not in (None, ""):
            return v
    return None


def records(path: Path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise UnicutError(f"{path.name} 의 글자 인코딩을 알 수 없습니다.", "UTF-8 로 저장한 파일을 넣어주세요.")

    ext = path.suffix.lower()
    if ext in (".json", ".jsonl", ".ndjson"):
        t = text.strip()
        try:
            data = json.loads(t)
        except ValueError:
            data = [json.loads(line) for line in t.splitlines() if line.strip().startswith("{")]
        if isinstance(data, dict):
            for k in LIST_KEYS:
                if isinstance(data.get(k), list):
                    data = data[k]
                    break
            else:
                data = [data]
        return [x for x in data if isinstance(x, dict)]
    if ext == ".csv":
        return list(csv.DictReader(io.StringIO(text)))
    # .txt — 줄 맨 앞의 시각만 봅니다
    out = []
    for line in text.splitlines():
        m = DATETIME.search(line[:40]) or HMS.match(line)
        if m:
            out.append({"time": m.group(0).strip("[] ")})
    return out


def load_events(path: str | Path, started_at: str | None, duration: float, label: str) -> list[tuple[float, float]]:
    """[(영상 안의 초, 금액)] 목록. 금액이 없으면 0."""
    p = Path(path)
    if not p.exists():
        raise UnicutError(f"{label} 파일을 찾지 못했습니다: {p}", "파일 위치를 다시 골라주세요.")
    recs = records(p)
    if not recs:
        raise UnicutError(f"{label} 파일에서 읽을 줄이 없습니다.", "파일 안에 시각이 들어 있는지 확인해주세요.")

    start_dt = None
    if started_at:
        try:
            start_dt = datetime.fromisoformat(started_at)
        except ValueError:
            raise UnicutError("방송 시작 시각 형식이 맞지 않습니다.", "예) 2026-12-29 21:00:00")

    out, missing_start, unread = [], False, 0
    for r in recs:
        t = parse_time(pick(r, TIME_KEYS))
        if t is None:
            unread += 1
            continue
        kind, v = t
        if kind == "abs":
            if start_dt is None:
                missing_start = True
                continue
            sec = (v - start_dt).total_seconds()  # type: ignore[operator]
        else:
            sec = float(v)  # type: ignore[arg-type]
        if 0 <= sec <= duration:
            out.append((sec, parse_amount(pick(r, AMOUNT_KEYS))))

    if missing_start and not out:
        raise UnicutError(f"{label} 기록이 실제 시각(날짜·시간)으로 되어 있습니다.",
                          "프로젝트 설정에서 '방송 시작 시각' 을 적어주세요. 그 시각을 기준으로 영상 위치를 맞춥니다.")
    if not out:
        raise UnicutError(f"{label} 기록이 영상 시간과 하나도 겹치지 않습니다 (읽은 줄 {len(recs)}개, 시각을 못 읽은 줄 {unread}개).",
                          "방송 시작 시각이 맞는지, 이 방송의 기록 파일이 맞는지 확인해주세요.")
    return sorted(out)
