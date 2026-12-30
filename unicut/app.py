"""unicut 화면 서버 — 이 PC 안에서만 열립니다 (127.0.0.1).

브라우저 화면(web/) ↔ 이 서버 ↔ 작업 대기열(worker) 구조입니다.
화면은 요청만 넣고 바로 돌아오며, 무거운 일은 일꾼이 뒤에서 처리합니다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import time

from . import analyze, assets, captions, db, export_xml, fetcher, hardware, learner, llm, nl_edit, presets, sfx, thumbnail, watcher, worker
from .aspects import UnicutError, log, safe_api
from .paths import DOWNLOAD_DIR, OUTPUT_DIR, WEB_DIR, WORK_DIR

PORT = int(os.environ.get("UNICUT_PORT", "5530"))
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

app = FastAPI(title="unicut", docs_url=None, redoc_url=None)


@app.middleware("http")
async def only_local(request: Request, call_next):
    # 다른 웹사이트가 이 PC 의 unicut 에 몰래 요청하지 못하게 (DNS 리바인딩 방지)
    if request.headers.get("host") not in ALLOWED_HOSTS:
        return JSONResponse({"ok": False, "error": {"what": "허용되지 않은 주소입니다."}}, status_code=403)
    origin = request.headers.get("origin")
    if origin and origin.split("//", 1)[-1] not in ALLOWED_HOSTS:
        return JSONResponse({"ok": False, "error": {"what": "허용되지 않은 요청입니다."}}, status_code=403)
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def ok(**kw):
    return {"ok": True, **kw}


# ---------- 버전 ----------
@app.get("/api/version")
@safe_api
def version():
    from . import __version__
    return ok(version=__version__)


# ---------- 사양 ----------
@app.get("/api/hardware")
@safe_api
def get_hardware():
    return ok(profile=hardware.load().to_dict())


@app.post("/api/hardware/detect")
@safe_api
def redetect():
    return ok(profile=hardware.detect().to_dict())


@app.post("/api/hardware")
@safe_api
def set_hardware(body: dict):
    return ok(profile=hardware.override(body).to_dict())


# ---------- 프로젝트 ----------
def clean_path(v) -> str | None:
    v = (v or "").strip().strip('"')
    return v or None


@app.get("/api/projects")
@safe_api
def projects():
    items = db.list_projects()
    for p in items:
        jobs = db.jobs_for(p["id"])
        p["job"] = jobs[0] if jobs else None
    return ok(projects=items)


@app.post("/api/projects")
@safe_api
def create(body: dict):
    video = clean_path(body.get("video_path"))
    if not video or not Path(video).is_file():
        raise UnicutError("영상 파일을 찾지 못했습니다.", "'찾아보기' 로 다시 골라주세요.")
    for key, label in (("chat_path", "채팅"), ("donation_path", "후원")):
        v = clean_path(body.get(key))
        if v and not Path(v).is_file():
            raise UnicutError(f"{label} 기록 파일을 찾지 못했습니다.", "비워두거나 다시 골라주세요.")
    name = (body.get("name") or Path(video).stem).strip()[:60]
    pid = db.create_project(
        name=name, video_path=str(Path(video).resolve()),
        chat_path=clean_path(body.get("chat_path")), donation_path=clean_path(body.get("donation_path")),
        started_at=(body.get("started_at") or "").replace("T", " ").strip() or None,
        keywords=(body.get("keywords") or "").strip(), out_dir=clean_path(body.get("out_dir")))
    db.enqueue(pid, "analyze", {"speech_mode": speech_mode_of(body), "lang_mode": lang_mode_of(body)})
    return ok(id=pid)


def speech_mode_of(body: dict) -> str:
    m = body.get("speech_mode") or ("off" if body.get("skip_speech") else "auto")
    return m if m in ("auto", "fast", "full", "off") else "auto"


def lang_mode_of(body: dict) -> str:
    return "auto" if body.get("lang_mode") == "auto" else "ko"


# ---------- 주소로 가져오기 ----------
@app.post("/api/import/check")
@safe_api
def import_check(body: dict):
    """주소를 알아보고, 채널 주소면 최근 다시보기 목록을 돌려줍니다."""
    kind, url = fetcher.classify(body.get("url", ""))
    if kind.endswith("_list"):
        items = fetcher.list_channel(url, limit=int(body.get("limit") or 12))
        # 다음에 버튼 하나로 다시 볼 수 있게 채널을 기억해둡니다
        saved = db.get_setting("channels", {}) or {}
        saved["kick" if kind == "kick_list" else "soop"] = url.rstrip("/").split("/")[-2 if kind == "soop_list" else -2]
        db.set_setting("channels", saved)
        for it in items:
            p = db.project_by_source(it["url"])
            it["project_id"] = p["id"] if p else None
        return ok(kind=kind, url=url, items=items)
    return ok(kind=kind, url=url, items=[])


@app.post("/api/import")
@safe_api
def import_url(body: dict):
    kind, url = fetcher.classify(body.get("url", ""))
    if kind.endswith("_list"):
        raise UnicutError("채널 주소입니다.", "목록에서 받을 다시보기를 골라주세요.")
    have = db.project_by_source(url)
    if have and not body.get("again"):
        return ok(id=have["id"], existing=True)
    pid = db.create_project(name=(body.get("title") or "받는 중 — " + url.rsplit("/", 1)[-1])[:60], source_url=url,
                            chat_path=clean_path(body.get("chat_path")), donation_path=clean_path(body.get("donation_path")),
                            keywords=(body.get("keywords") or "").strip(), status="downloading")
    db.enqueue(pid, "download", {
        "url": url, "speech_mode": speech_mode_of(body), "lang_mode": lang_mode_of(body),
        "auto_render": bool(body.get("auto_render", False)),
    })
    return ok(id=pid, existing=False)


# ---------- 설정 ----------
@app.get("/api/settings")
@safe_api
def get_settings():
    return ok(watch=db.get_setting("watch", {}) or {}, channels=db.get_setting("channels", {}) or {},
              download_dir=db.get_setting("download_dir") or str(DOWNLOAD_DIR), downloader=fetcher.version())


@app.put("/api/settings")
@safe_api
def put_settings(body: dict):
    if "watch" in body:
        w = body["watch"] or {}
        d = clean_path(w.get("dir"))
        if w.get("on") and (not d or not Path(d).is_dir()):
            raise UnicutError("감시할 폴더를 찾지 못했습니다.", "'찾아보기' 로 폴더를 골라주세요.")
        old = db.get_setting("watch", {}) or {}
        since = old.get("since") if old.get("on") and old.get("dir") == d else time.time()
        db.set_setting("watch", {"on": bool(w.get("on")), "dir": d, "since": since,
                                 "speech_mode": w.get("speech_mode") or "auto", "keywords": (w.get("keywords") or "").strip()})
    if "download_dir" in body:
        d = clean_path(body.get("download_dir"))
        if d and not Path(d).is_dir():
            raise UnicutError("받을 폴더를 찾지 못했습니다.", "'찾아보기' 로 폴더를 골라주세요.")
        db.set_setting("download_dir", d)
    return get_settings.__wrapped__()


@app.post("/api/tools/update-downloader")
@safe_api
def update_downloader():
    return ok(version=fetcher.update_downloader())


@app.get("/api/projects/{pid}")
@safe_api
def project(pid: int):
    p = db.get_project(pid)
    if not p:
        raise UnicutError("없는 프로젝트입니다.")
    tl = WORK_DIR / f"p{pid}" / "timeline.json"
    corr = db.corrections()
    cands = db.candidates(pid)
    for c in cands:
        c["text"] = captions.apply_corrections(c["text"], corr)
        c["edited"] = c.get("captions") is not None
        c.pop("captions", None)
    return ok(project=p, jobs=db.jobs_for(pid), candidates=cands,
              timeline=json.loads(tl.read_text(encoding="utf-8")) if tl.exists() else None,
              outputs=db.outputs(pid), out_dir=p.get("out_dir") or str(OUTPUT_DIR / safe(p["name"])),
              labels=analyze.LABELS)


def safe(name: str) -> str:
    from .render import safe_name
    return safe_name(name)


@app.patch("/api/projects/{pid}")
@safe_api
def edit(pid: int, body: dict):
    allowed = {"name", "keywords", "chat_path", "donation_path", "started_at", "out_dir"}
    changes = {}
    for k, v in body.items():
        if k not in allowed:
            continue
        if k.endswith("_path") or k == "out_dir":
            v = clean_path(v)
            if v and k != "out_dir" and not Path(v).is_file():
                raise UnicutError("파일을 찾지 못했습니다.", "다시 골라주세요.")
        elif k == "started_at":
            v = (v or "").replace("T", " ").strip() or None
        changes[k] = v
    db.update_project(pid, **changes)
    return ok(project=db.get_project(pid))


@app.post("/api/projects/{pid}/analyze")
@safe_api
def reanalyze(pid: int, body: dict | None = None):
    body = body or {}
    genre = str(body.get("genre") or "nightlife")
    if genre not in ("nightlife", "vlog", "talk"):
        genre = "nightlife"
    jid = db.enqueue(pid, "analyze", {"force": bool(body.get("force")), "speech_mode": speech_mode_of(body), "lang_mode": lang_mode_of(body), "genre": genre})
    return ok(job_id=jid)


@app.post("/api/projects/{pid}/render")
@safe_api
def export(pid: int, body: dict | None = None):
    body = body or {}
    bgm = clean_path(body.get("short_bgm"))
    if bgm and not (Path(bgm).is_file() or Path(bgm).is_dir()):
        raise UnicutError("BGM 파일 또는 폴더를 찾지 못했습니다.", "비워두거나 다시 골라주세요.")
    jid = db.enqueue(pid, "render", {
        "shorts": bool(body.get("shorts", True)), "highlight": bool(body.get("highlight", True)),
        "subtitles_short": bool(body.get("subtitles_short", True)),
        "subtitles_highlight": bool(body.get("subtitles_highlight", False)),
        "short_style": str(body.get("short_style") or "variety"),
        "short_layout": str(body.get("short_layout") or "crop"),
        "short_title_bar": bool(body.get("short_title_bar", True)),
        "short_hook": bool(body.get("short_hook", False)),
        "short_jumpcut": bool(body.get("short_jumpcut", True)),
        "short_color": str(body.get("short_color") or "warm"),
        "short_zoom": bool(body.get("short_zoom", True)),
        "short_callout": bool(body.get("short_callout", True)),
        "short_sfx": bool(body.get("short_sfx", True)),
        "short_bgm": bgm or "",
        "short_font": str(body.get("short_font") or "blackhansans"),
        "short_bgm_id": str(body.get("short_bgm_id") or ""),
        "thumbnails": bool(body.get("thumbnails", True)),
    })
    return ok(job_id=jid)


@app.post("/api/projects/{pid}/export-xml")
@safe_api
def export_project_xml(pid: int):
    """Premiere Pro / DaVinci Resolve 용 타임라인 XML 을 재인코딩 없이 즉시 저장합니다."""
    p = db.get_project(pid)
    if not p:
        raise UnicutError("없는 프로젝트입니다.")
    if not p.get("video_path") or not Path(p["video_path"]).is_file():
        raise UnicutError("원본 영상 파일을 찾지 못했습니다.", "영상 위치가 바뀌지 않았는지 확인해주세요.")
    cands = db.candidates(pid)
    if not cands:
        raise UnicutError("내보낼 후보가 없습니다.", "먼저 분석을 끝내주세요.")
    out_dir = Path(p.get("out_dir") or (OUTPUT_DIR / safe(p["name"])))
    xml_path = out_dir / "편집용_타임라인.xml"
    export_xml.write_xmeml(xml_path, p, cands)
    db.add_output(pid, None, "xml", str(xml_path))
    return ok(path=str(xml_path), outputs=db.outputs(pid))


@app.delete("/api/projects/{pid}")
@safe_api
def remove(pid: int):
    # 원본 영상과 내보낸 결과물은 건드리지 않습니다. 분석 기록만 지웁니다.
    for j in db.jobs_for(pid):
        if j["status"] in ("queued", "running"):
            raise UnicutError("작업이 돌고 있는 프로젝트입니다.", "먼저 작업을 멈춰주세요.")
    db.delete_project(pid)
    work = WORK_DIR / f"p{pid}"
    if work.exists():
        for f in work.iterdir():
            f.unlink(missing_ok=True)
        work.rmdir()
    return ok()


@app.patch("/api/candidates/{cid}")
@safe_api
def edit_candidate(cid: int, body: dict):
    if "start" in body and "end" in body and float(body["end"]) - float(body["start"]) < 3:
        raise UnicutError("구간이 너무 짧습니다.", "3초 이상으로 잡아주세요.")
    if "crop_x" in body and "edit_ops" not in body:  # 사람이 자를 위치를 직접 정하면 얼굴 따라가기를 끕니다
        ops = (db.get_candidate(cid) or {}).get("edit_ops")
        body = {**body, "edit_ops": {**(ops if isinstance(ops, dict) else {}), "track": False}}
    return ok(candidate=db.update_candidate(cid, **body))


@app.post("/api/candidates/{cid}/nl-edit")
@safe_api
def nl_edit_candidate(cid: int, body: dict | None = None):
    """말로 시키는 AI 편집 명령(배속·앞뒤컷·잡음제거·NG삭제·모션배너·구독아웃트로)을 즉시 반영합니다."""
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    cmd = str((body or {}).get("command") or "").strip()
    changes, notes = nl_edit.parse_edit_command(cmd, c)
    if not changes:
        raise UnicutError("인식된 편집 명령이 없습니다.", "예) 앞 2초 잘라, 1.15배속, 잡음 제거, NG 삭제, 배너 '호치민 1군', 아웃트로")
    updated = db.update_candidate(cid, **changes)
    return ok(candidate=updated, notes=notes)


@app.post("/api/candidates/{cid}/thumbnail")
@safe_api
def make_candidate_thumbnail(cid: int, body: dict | None = None):
    """후보 1개의 유튜브/쇼츠 썸네일(.jpg)을 0.4초 만에 즉시 생성합니다."""
    body = body or {}
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    p = db.get_project(c["project_id"])
    if not p or not p.get("video_path") or not Path(p["video_path"]).is_file():
        raise UnicutError("원본 영상 파일을 찾지 못했습니다.")
    work = WORK_DIR / f"p{c['project_id']}"
    tfile = work / "transcript.json"
    segs = json.loads(tfile.read_text(encoding="utf-8")) if tfile.exists() else []
    lns = captions.lines_for(c, segs, db.corrections())
    title = str(body.get("title") or c.get("title") or captions.auto_title(c, lns, max_len=20)).strip()
    badge = str(body.get("badge") if body.get("badge") is not None else thumbnail.badge_for(c)).strip()
    vertical = bool(body.get("vertical", c["kind"] == "short"))
    font_id = str(body.get("font_id") or "blackhansans")
    t_ov = float(body["t"]) if body.get("t") is not None else None
    out_jpg = work / f"thumb_c{cid}.jpg"
    thumbnail.render_thumbnail(
        p["video_path"], out_jpg, work, title,
        float(c["start"]), float(c["peak"]), float(c["end"]),
        src_w=int(p.get("width") or 1920), src_h=int(p.get("height") or 1080),
        crop_x=float(c.get("crop_x", 0.5)), vertical=vertical,
        badge=badge, font_id=font_id, t_override=t_ov,
    )
    return ok(url=f"/api/candidates/{cid}/thumbnail.jpg?v={int(time.time() * 1000)}", path=str(out_jpg))


@app.get("/api/candidates/{cid}/thumbnail.jpg")
def get_candidate_thumbnail(cid: int):
    c = db.get_candidate(cid)
    if not c:
        return JSONResponse({"ok": False, "error": "없는 후보"}, status_code=404)
    p = WORK_DIR / f"p{c['project_id']}" / f"thumb_c{cid}.jpg"
    if not p.is_file():
        return JSONResponse({"ok": False, "error": "아직 썸네일이 없습니다."}, status_code=404)
    return FileResponse(p, media_type="image/jpeg")


def transcript(pid: int) -> list[dict]:
    t = WORK_DIR / f"p{pid}" / "transcript.json"
    return json.loads(t.read_text(encoding="utf-8")) if t.exists() else []


@app.get("/api/candidates/{cid}/captions")
@safe_api
def get_captions(cid: int):
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    return ok(lines=captions.lines_for(c, transcript(c["project_id"]), db.corrections()),
              edited=c.get("captions") is not None)


@app.put("/api/candidates/{cid}/captions")
@safe_api
def put_captions(cid: int, body: dict):
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    lines = captions.clean_lines(body.get("lines"), float(c["start"]), float(c["end"]))
    db.set_captions(cid, lines)
    return ok(lines=lines, edited=True)


@app.delete("/api/candidates/{cid}/captions")
@safe_api
def reset_captions(cid: int):
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    db.set_captions(cid, None)
    return ok(lines=captions.lines_for({**c, "captions": None}, transcript(c["project_id"]), db.corrections()), edited=False)


# ---------- 교정 사전 ----------
@app.get("/api/dictionary")
@safe_api
def dictionary():
    return ok(items=db.corrections())


@app.post("/api/dictionary")
@safe_api
def add_word(body: dict):
    wrong = (body.get("wrong") or "").strip()
    right = (body.get("right") or "").strip()
    if not wrong or not right:
        raise UnicutError("틀린 말과 맞는 말을 둘 다 적어주세요.")
    if wrong == right:
        raise UnicutError("틀린 말과 맞는 말이 같습니다.")
    if len(wrong) > 40 or len(right) > 40:
        raise UnicutError("40자까지 적을 수 있습니다.")
    db.add_correction(wrong, right)
    return ok(items=db.corrections())


@app.delete("/api/dictionary/{did}")
@safe_api
def del_word(did: int):
    db.delete_correction(did)
    return ok(items=db.corrections())


# ---------- 개인화 가중치 · 요구 학습 · 로컬 LLM ----------
@app.get("/api/learning")
@safe_api
def learning_status():
    return ok(learning=learner.status(analyze.WEIGHTS), ollama=llm.detect_ollama())


@app.get("/api/llm/status")
@safe_api
def llm_status():
    return ok(ollama=llm.detect_ollama())


@app.post("/api/candidates/{cid}/ai-title")
@safe_api
def ai_title(cid: int, body: dict | None = None):
    c = db.get_candidate(cid)
    if not c:
        raise UnicutError("없는 후보입니다.")
    p = db.get_project(c["project_id"]) or {}
    lines = captions.lines_for(c, transcript(c["project_id"]), db.corrections())
    res = llm.suggest_titles_and_story(c, lines, model=(body or {}).get("model"), video_path=p.get("video_path") or "")
    return ok(**res)


@app.post("/api/learning/fit")
@safe_api
def learning_fit():
    return ok(learning=learner.fit_from_db(analyze.WEIGHTS))


@app.put("/api/learning/prefs")
@safe_api
def learning_prefs(body: dict):
    prefs, applied = learner.set_prefs(body or {})
    return ok(prefs=prefs, applied=applied, learning=learner.status(analyze.WEIGHTS))


@app.delete("/api/learning")
@safe_api
def learning_reset():
    return ok(learning=learner.reset(analyze.WEIGHTS))


# ---------- 무료 에셋 허브 (폰트 · 효과음 · BGM) · 프리셋 ----------
@app.get("/api/assets")
@safe_api
def get_assets():
    return ok(**assets.catalog())


@app.post("/api/assets/font/{fid}")
@safe_api
def download_font(fid: str):
    fam, fp = assets.ensure_font(fid, auto_download=True)
    return ok(family=fam, installed=fp is not None or fid == "system", **assets.catalog())


@app.get("/api/assets/sfx/{sid}")
def preview_sfx(sid: str):
    return FileResponse(sfx.ensure_sfx(sid), media_type="audio/wav")


@app.get("/api/assets/bgm/{bid}")
def preview_bgm(bid: str):
    return FileResponse(sfx.ensure_bgm(bid), media_type="audio/wav")


@app.get("/api/presets")
@safe_api
def get_presets():
    return ok(presets=presets.list_all())


@app.post("/api/presets")
@safe_api
def save_preset(body: dict):
    try:
        item = presets.save_custom(body.get("name", ""), body.get("options") or {})
    except ValueError as e:
        raise UnicutError(str(e))
    return ok(preset=item, presets=presets.list_all())


@app.delete("/api/presets/{pid}")
@safe_api
def delete_preset(pid: str):
    return ok(presets=presets.delete_custom(pid))


# ---------- 대기열 ----------
@app.get("/api/queue")
@safe_api
def queue():
    return ok(jobs=db.queue_view())


@app.post("/api/jobs/{jid}/cancel")
@safe_api
def cancel(jid: int):
    db.request_cancel(jid)
    return ok()


# ---------- 파일 ----------
@app.get("/api/video/{pid}")
def video(pid: int):
    p = db.get_project(pid)
    preview = WORK_DIR / f"p{pid}" / "preview.mp4"
    if preview.is_file():  # 브라우저가 원본을 못 틀 때 만든 가벼운 영상
        return FileResponse(preview)
    if not p or not Path(p["video_path"]).is_file():
        return JSONResponse({"ok": False}, status_code=404)
    return FileResponse(p["video_path"])  # 구간 요청(Range)을 지원해서 긴 영상도 바로 넘겨볼 수 있습니다


@app.get("/api/output/{oid}")
def output_file(oid: int, pid: int):
    for o in db.outputs(pid):
        if o["id"] == oid and Path(o["path"]).is_file():
            return FileResponse(o["path"])
    return JSONResponse({"ok": False}, status_code=404)


_pick_lock = threading.Lock()
FILTERS = {
    "video": [("영상", "*.mp4 *.mkv *.ts *.mov *.flv *.webm"), ("모든 파일", "*.*")],
    "log": [("기록 파일", "*.json *.jsonl *.csv *.txt"), ("모든 파일", "*.*")],
    "audio": [("오디오(BGM)", "*.mp3 *.wav *.m4a *.ogg *.flac"), ("모든 파일", "*.*")],
}


@app.post("/api/pick")
@safe_api
def pick(body: dict):
    """이 PC 의 파일 고르기 창을 엽니다 (브라우저는 보안상 실제 경로를 못 알려주기 때문)."""
    kind = body.get("kind", "video")
    result = {}

    def ask():
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "folder":
            result["path"] = filedialog.askdirectory(title="결과물을 저장할 폴더")
        else:
            result["path"] = filedialog.askopenfilename(title="파일 고르기", filetypes=FILTERS.get(kind, FILTERS["log"]))
        root.destroy()

    with _pick_lock:
        t = threading.Thread(target=ask)
        t.start()
        t.join(timeout=600)
    return ok(path=result.get("path") or "")


@app.post("/api/open")
@safe_api
def open_folder(body: dict):
    """결과물 폴더 열기 — 프로젝트의 결과물 폴더만 엽니다."""
    pid = int(body.get("project_id", 0))
    p = db.get_project(pid)
    if not p:
        raise UnicutError("없는 프로젝트입니다.")
    folder = Path(p.get("out_dir") or (OUTPUT_DIR / safe(p["name"])))
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(folder)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])
    return ok(path=str(folder))


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")


def main():
    import uvicorn
    db.init()
    worker.start()
    watcher.start()
    url = f"http://127.0.0.1:{PORT}/"
    print("")
    print("  unicut 이 켜졌습니다.")
    print(f"  주소 : {url}")
    print("  이 창을 닫으면 unicut 도 꺼집니다. (하던 작업은 다음에 켜면 이어서 합니다)")
    print("")
    if not os.environ.get("UNICUT_NO_BROWSER"):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
    except OSError as e:
        log.error("서버를 띄우지 못했습니다: %s", e)
        print(f"\n  [!] {PORT} 포트를 이미 쓰고 있습니다. unicut 이 이미 켜져 있는지 확인해주세요.\n")


if __name__ == "__main__":
    main()
