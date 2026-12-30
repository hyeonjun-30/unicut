"""SQLite 저장소. 프로젝트 · 작업 대기열 · 하이라이트 후보 · 내보낸 파일.

한 PC 에서 혼자 쓰는 프로그램이라 서버 DB 대신 파일 하나(data/unicut.db)로 충분합니다.
작업 대기열도 여기에 둡니다 — 프로그램을 껐다 켜도 하던 작업을 이어서 합니다.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from .paths import DB_PATH

_lock = threading.Lock()

SCHEMA = """
create table if not exists projects (
  id            integer primary key,
  name          text not null,
  video_path    text not null,
  chat_path     text,
  donation_path text,
  started_at    text,                 -- 방송 시작 시각 (채팅·후원 기록이 실제 시각일 때 맞추는 기준)
  keywords      text not null default '',
  duration      real,
  width         integer,
  height        integer,
  status        text not null default 'new',   -- new / downloading / analyzing / ready / rendering / done / failed
  out_dir       text,
  created_at    real not null
);

create table if not exists jobs (
  id           integer primary key,
  project_id   integer not null references projects(id) on delete cascade,
  kind         text not null,                  -- analyze / render
  status       text not null default 'queued', -- queued / running / done / failed / cancelling / cancelled
  stage        text not null default '',
  progress     real not null default 0,
  done_stages  text not null default '[]',     -- 끝난 단계 — 다시 시작하면 건너뜀
  payload      text not null default '{}',
  error        text,
  created_at   real not null,
  updated_at   real not null
);
create index if not exists jobs_status on jobs(status, id);

create table if not exists candidates (
  id          integer primary key,
  project_id  integer not null references projects(id) on delete cascade,
  kind        text not null,                   -- short / highlight
  rank        integer not null,
  start       real not null,
  end         real not null,
  peak        real not null,
  score       real not null,
  reasons     text not null default '{}',      -- 신호별 점수 {"speech":0.8, "chat":0.4 ...}
  text        text not null default '',        -- 그 구간 자막 미리보기
  picked      integer not null default 0,
  crop_x      real not null default 0.5,       -- 세로로 자를 때 가로 위치 (0 왼쪽 ~ 1 오른쪽)
  title       text not null default ''
);
create index if not exists candidates_project on candidates(project_id, kind, rank);

-- 설정 (폴더 감시, 자주 쓰는 채널 등) — 이름 → JSON 값
create table if not exists settings (
  key    text primary key,
  value  text not null
);

-- 교정 사전 — 음성 인식이 자주 틀리는 말 (별명, 고유명사). 이 PC 의 모든 프로젝트에 적용
create table if not exists corrections (
  id          integer primary key,
  wrong       text not null unique,
  right       text not null,
  created_at  real not null
);

create table if not exists outputs (
  id          integer primary key,
  project_id  integer not null references projects(id) on delete cascade,
  job_id      integer,
  kind        text not null,
  path        text not null,
  created_at  real not null
);
"""


def connect() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("pragma journal_mode=wal")
    c.execute("pragma foreign_keys=on")
    return c


@contextmanager
def tx():
    with _lock:
        c = connect()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()


def init() -> None:
    with tx() as c:
        c.executescript(SCHEMA)
        # 0.1 → 0.2: 후보마다 사람이 고친 자막을 저장하는 칸
        cols = {r["name"] for r in c.execute("pragma table_info(candidates)").fetchall()}
        if "captions" not in cols:
            c.execute("alter table candidates add column captions text")
        # 0.6 → 0.7: 후보별 간편 타임라인 편집 기록 (중간 자르기 cuts · 배속 speed · 효과음 sfx)
        if "edit_ops" not in cols:
            c.execute("alter table candidates add column edit_ops text")
        # 0.2 → 0.3: 주소로 받은 영상이면 그 주소
        pcols = {r["name"] for r in c.execute("pragma table_info(projects)").fetchall()}
        if "source_url" not in pcols:
            c.execute("alter table projects add column source_url text")
        # 프로그램이 꺼질 때 돌던 작업은 대기열 맨 앞으로 되돌립니다 (끝난 단계는 건너뜀)
        c.execute("update jobs set status='queued' where status='running'")
        c.execute("update jobs set status='cancelled' where status='cancelling'")


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in ("reasons", "done_stages", "payload", "error", "captions", "edit_ops"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


def rows(rs) -> list[dict]:
    return [row(r) for r in rs]


def now() -> float:
    return time.time()


# ---------- 프로젝트 ----------
def create_project(**kw) -> int:
    with tx() as c:
        cur = c.execute(
            "insert into projects (name, video_path, chat_path, donation_path, started_at, keywords, out_dir, source_url, status, created_at)"
            " values (?,?,?,?,?,?,?,?,?,?)",
            (kw["name"], kw.get("video_path") or "", kw.get("chat_path"), kw.get("donation_path"), kw.get("started_at"),
             kw.get("keywords", ""), kw.get("out_dir"), kw.get("source_url"), kw.get("status", "new"), now()))
        return cur.lastrowid


def project_by_video(path: str) -> dict | None:
    with tx() as c:
        return row(c.execute("select * from projects where video_path=? limit 1", (path,)).fetchone())


def project_by_source(url: str) -> dict | None:
    with tx() as c:
        return row(c.execute("select * from projects where source_url=? order by id desc limit 1", (url,)).fetchone())


# ---------- 설정 ----------
def get_setting(key: str, default=None):
    with tx() as c:
        r = c.execute("select value from settings where key=?", (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except ValueError:
        return default


def set_setting(key: str, value) -> None:
    with tx() as c:
        c.execute("insert into settings (key, value) values (?,?) on conflict(key) do update set value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))


def get_project(pid: int) -> dict | None:
    with tx() as c:
        return row(c.execute("select * from projects where id=?", (pid,)).fetchone())


def list_projects() -> list[dict]:
    with tx() as c:
        return rows(c.execute("select * from projects order by id desc").fetchall())


def update_project(pid: int, **kw) -> None:
    if not kw:
        return
    keys = ", ".join(f"{k}=?" for k in kw)
    with tx() as c:
        c.execute(f"update projects set {keys} where id=?", (*kw.values(), pid))


def delete_project(pid: int) -> None:
    with tx() as c:
        c.execute("delete from projects where id=?", (pid,))


# ---------- 작업 대기열 ----------
def enqueue(pid: int, kind: str, payload: dict | None = None) -> int:
    with tx() as c:
        busy = c.execute("select id from jobs where project_id=? and kind=? and status in ('queued','running')",
                         (pid, kind)).fetchone()
        if busy:
            return busy["id"]  # 같은 일을 두 번 넣지 않습니다
        t = now()
        cur = c.execute("insert into jobs (project_id, kind, payload, created_at, updated_at) values (?,?,?,?,?)",
                        (pid, kind, json.dumps(payload or {}, ensure_ascii=False), t, t))
        return cur.lastrowid


def claim_next() -> dict | None:
    """대기 중인 작업 하나를 '돌리는 중' 으로 바꾸고 가져옵니다. 오래된 것부터."""
    with tx() as c:
        r = c.execute("select * from jobs where status='queued' order by id limit 1").fetchone()
        if not r:
            return None
        c.execute("update jobs set status='running', updated_at=? where id=?", (now(), r["id"]))
        d = row(r)
        d["status"] = "running"
        return d


def update_job(jid: int, **kw) -> None:
    kw["updated_at"] = now()
    for k in ("done_stages", "error", "payload"):
        if k in kw and not isinstance(kw[k], str) and kw[k] is not None:
            kw[k] = json.dumps(kw[k], ensure_ascii=False)
    keys = ", ".join(f"{k}=?" for k in kw)
    with tx() as c:
        c.execute(f"update jobs set {keys} where id=?", (*kw.values(), jid))


def get_job(jid: int) -> dict | None:
    with tx() as c:
        return row(c.execute("select * from jobs where id=?", (jid,)).fetchone())


def jobs_for(pid: int) -> list[dict]:
    with tx() as c:
        return rows(c.execute("select * from jobs where project_id=? order by id desc limit 20", (pid,)).fetchall())


def queue_view() -> list[dict]:
    with tx() as c:
        return rows(c.execute(
            "select j.*, p.name as project_name from jobs j join projects p on p.id=j.project_id"
            " where j.status in ('queued','running','cancelling') order by j.id").fetchall())


def request_cancel(jid: int) -> None:
    with tx() as c:
        c.execute("update jobs set status=case status when 'queued' then 'cancelled' else 'cancelling' end,"
                  " updated_at=? where id=? and status in ('queued','running')", (now(), jid))


def job_status(jid: int) -> str:
    with tx() as c:
        r = c.execute("select status from jobs where id=?", (jid,)).fetchone()
        return r["status"] if r else "cancelled"


# ---------- 후보 ----------
def replace_candidates(pid: int, items: list[dict]) -> None:
    with tx() as c:
        c.execute("delete from candidates where project_id=?", (pid,))
        for it in items:
            c.execute(
                "insert into candidates (project_id, kind, rank, start, end, peak, score, reasons, text, picked, crop_x, title)"
                " values (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, it["kind"], it["rank"], it["start"], it["end"], it["peak"], it["score"],
                 json.dumps(it["reasons"], ensure_ascii=False), it["text"], it.get("picked", 0), it.get("crop_x", 0.5),
                 it.get("title", "")))


def candidates(pid: int, kind: str | None = None) -> list[dict]:
    with tx() as c:
        if kind:
            return rows(c.execute("select * from candidates where project_id=? and kind=? order by rank",
                                  (pid, kind)).fetchall())
        return rows(c.execute("select * from candidates where project_id=? order by kind, rank", (pid,)).fetchall())


def update_candidate(cid: int, **kw) -> dict | None:
    allowed = {"start", "end", "picked", "crop_x", "title", "edit_ops"}
    kw = {k: v for k, v in kw.items() if k in allowed}
    if "edit_ops" in kw and not isinstance(kw["edit_ops"], str) and kw["edit_ops"] is not None:
        kw["edit_ops"] = json.dumps(kw["edit_ops"], ensure_ascii=False)
    if kw:
        keys = ", ".join(f"{k}=?" for k in kw)
        with tx() as c:
            c.execute(f"update candidates set {keys} where id=?", (*kw.values(), cid))
    with tx() as c:
        return row(c.execute("select * from candidates where id=?", (cid,)).fetchone())


def set_captions(cid: int, lines: list | None) -> None:
    with tx() as c:
        c.execute("update candidates set captions=? where id=?",
                  (json.dumps(lines, ensure_ascii=False) if lines is not None else None, cid))


def get_candidate(cid: int) -> dict | None:
    with tx() as c:
        return row(c.execute("select * from candidates where id=?", (cid,)).fetchone())


# ---------- 교정 사전 ----------
def corrections() -> list[dict]:
    with tx() as c:
        return rows(c.execute("select * from corrections order by length(wrong) desc, id").fetchall())


def add_correction(wrong: str, right: str) -> None:
    with tx() as c:
        c.execute("insert into corrections (wrong, right, created_at) values (?,?,?)"
                  " on conflict(wrong) do update set right=excluded.right", (wrong, right, now()))


def delete_correction(cid: int) -> None:
    with tx() as c:
        c.execute("delete from corrections where id=?", (cid,))


# ---------- 결과물 ----------
def add_output(pid: int, jid: int, kind: str, path: str) -> None:
    with tx() as c:
        c.execute("delete from outputs where project_id=? and path=?", (pid, path))  # 같은 파일을 다시 만들면 한 줄만
        c.execute("insert into outputs (project_id, job_id, kind, path, created_at) values (?,?,?,?,?)",
                  (pid, jid, kind, path, now()))


def outputs(pid: int) -> list[dict]:
    """지금 폴더에 실제로 있는 결과물만 (지운 파일은 목록에서 뺍니다)."""
    from pathlib import Path
    with tx() as c:
        rs = rows(c.execute("select * from outputs where project_id=? order by id desc", (pid,)).fetchall())
    return [r for r in rs if Path(r["path"]).is_file()]
