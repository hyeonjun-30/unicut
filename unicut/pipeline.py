"""작업 단계 — 분석(analyze)과 내보내기(render).

단계를 잘게 나누고, 끝난 단계는 jobs.done_stages 에 적어둡니다.
프로그램이 꺼지거나 멈췄다가 다시 시작하면 끝난 단계는 건너뜁니다.

  분석 (빠르게 — 저사양 기본값)
    영상 확인 → [미리보기 영상] → 소리 꺼내기 → 소리 분석 → 채팅·후원 읽기
      → 1차 고르기(말 없이) → 후보 구간만 말 알아듣기 → 최종 고르기
  분석 (전체)
    영상 확인 → [미리보기 영상] → 소리 꺼내기 → 소리 분석 → 말 알아듣기(전체)
      → 채팅·후원 읽기 → 최종 고르기
  내보내기
    쇼츠 하나씩 → 하이라이트 조각 하나씩 → 이어 붙이기
"""
from __future__ import annotations

import json
import time
import wave
from pathlib import Path

import numpy as np

from . import analyze, audio_ai, captions, clip_ai, db, export_xml, fetcher, hardware, importers, learner, llm, render, thumbnail, transcribe, vision_ai
from .aspects import Cancelled, UnicutError, file_must_exist, log, stage
from .media import browser_can_play, probe, run_ffmpeg
from .paths import DOWNLOAD_DIR, OUTPUT_DIR, WORK_DIR

SPEECH_MODES = {"auto", "fast", "full", "off"}


class Ctx:
    """단계마다 넘기는 묶음. 진행률 알리기와 멈춤 확인도 여기서."""

    def __init__(self, job: dict):
        self.job = job
        self.pid = job["project_id"]
        self.project = db.get_project(self.pid) or {}
        if not self.project:
            raise UnicutError("프로젝트가 지워졌습니다.", "")
        self.work = WORK_DIR / f"p{self.pid}"
        self.work.mkdir(parents=True, exist_ok=True)
        self.profile = hardware.load()
        self.done: list[str] = list(job.get("done_stages") or [])
        self.payload: dict = job.get("payload") or {}
        self._last = 0.0
        self._stop_checked = 0.0
        self._stopped = False
        self.plan: list[tuple[str, float]] = []
        self.weights: dict[str, float] = {}
        self.base = 0.0
        self.key = ""
        self._model = None

    # 전체 진행률 = 지금까지 끝난 단계 비중 + 지금 단계 안에서의 진행
    def set_plan(self, plan: list[tuple[str, float]]):
        self.plan = plan
        total = sum(w for _, w in plan) or 1
        self.weights = {k: w / total for k, w in plan}

    def begin(self, key: str, label: str):
        self.key = key
        self.base = sum(self.weights.get(k, 0) for k, _ in self.plan if k in self.done)
        db.update_job(self.job["id"], stage=label, progress=round(self.base, 4))

    def progress(self, frac: float):
        now = time.time()
        if now - self._last < 0.5 and frac < 1:
            return
        self._last = now
        p = self.base + self.weights.get(self.key, 0) * max(0.0, min(1.0, frac))
        db.update_job(self.job["id"], progress=round(min(p, 0.999), 4))

    def should_stop(self) -> bool:
        now = time.time()
        if now - self._stop_checked > 0.7:
            self._stop_checked = now
            self._stopped = db.job_status(self.job["id"]) == "cancelling"
        return self._stopped

    def finish(self, key: str):
        if key not in self.done:
            self.done.append(key)
        db.update_job(self.job["id"], done_stages=self.done)

    def path(self, name: str) -> Path:
        return self.work / name

    def model(self):
        """음성 인식 모델은 한 작업 안에서 한 번만 불러옵니다 (불러오는 데만 몇 초~몇십 초)."""
        if self._model is None:
            self._model = transcribe.load_model(self.profile)
        return self._model


def step(ctx: Ctx, key: str, label: str, fn) -> None:
    if key in ctx.done:
        return
    if ctx.should_stop():
        raise Cancelled()
    ctx.begin(key, label)
    fn(ctx)
    ctx.finish(key)


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def speech_mode(ctx: Ctx) -> str:
    """'auto' 면 이 PC 에 맞게. 그래픽카드 VRAM 6GB 이상이면 전체, 아니면 후보 구간만."""
    m = ctx.payload.get("speech_mode") or ("off" if ctx.payload.get("skip_speech") else "auto")
    if m not in SPEECH_MODES:
        m = "auto"
    if m == "auto":
        big_gpu = ctx.profile.whisper_device == "cuda" and any(
            (g.get("vram_mb", 0) if isinstance(g, dict) else g.vram_mb) >= 6000 for g in ctx.profile.gpus)
        m = "full" if big_gpu else "fast"
    return m


def hotwords(ctx: Ctx) -> str:
    """교정 사전의 맞는 말 + 프로젝트 키워드 → 음성 인식에 미리 알려줄 말."""
    words = [c["right"] for c in db.corrections()]
    words += [k.strip() for k in (ctx.project.get("keywords") or "").split(",") if k.strip()]
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return " ".join(out[:60])


# ---------------------------------------------------------------------------
# 분석 단계
# ---------------------------------------------------------------------------
@stage("영상 확인")
def s_probe(ctx: Ctx):
    if not ctx.project.get("video_path"):
        raise UnicutError("아직 영상을 받지 않았습니다.", "받기가 끝난 뒤에 분석합니다. 받기를 '다시 하기' 해주세요.")
    src = file_must_exist(ctx.project["video_path"], "영상")
    info = probe(src)
    db.update_project(ctx.pid, duration=info["duration"], width=info["width"], height=info["height"])
    ctx.project.update(info)
    write_json(ctx.path("probe.json"), info)


@stage("미리보기 영상 만들기")
def s_preview(ctx: Ctx):
    info = read_json(ctx.path("probe.json")) or probe(ctx.project["video_path"])
    if browser_can_play(info):
        ctx.path("preview.mp4").unlink(missing_ok=True)
        return  # 원본을 그대로 틀 수 있으면 만들지 않습니다 (시간 아끼기)
    render.make_preview(ctx.project["video_path"], info, ctx.path("preview.mp4"), ctx.profile, ctx.progress, ctx.should_stop)


@stage("소리 꺼내기", retries=1)
def s_audio(ctx: Ctx):
    out = ctx.path("audio.wav")
    tmp = ctx.path("audio.tmp.wav")
    # 숲·킥 영상은 소리가 화면보다 늦게 시작하거나 중간이 비어 있을 때가 있습니다. 그대로 뽑으면 빈 만큼 당겨져서
    # 자막이 통째로 어긋납니다(실측 1.21초). 빈 곳을 무음으로 채워 영상 시각과 똑같이 맞춥니다.
    run_ffmpeg(["-i", str(Path(ctx.project["video_path"]).resolve()), "-vn",
                "-af", "aresample=async=1:min_hard_comp=0.05:first_pts=0", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", "-f", "wav", str(tmp)],
               ctx.project["duration"], ctx.progress, ctx.should_stop, what="소리 꺼내기")
    write_json(ctx.path("audio_sync.json"), {"v": 1})
    tmp.replace(out)  # 다 끝난 뒤에만 이름을 바꿔서, 중간에 끊긴 파일을 완성본으로 착각하지 않게


@stage("소리 분석")
def s_loud(ctx: Ctx):
    wav = str(ctx.path("audio.wav"))
    feats = analyze.audio_features_per_second(wav)
    vad, vad_spans = analyze.speech_activity_per_second(wav)
    np.save(ctx.path("loud.npy"), feats["loud"])
    np.savez_compressed(
        ctx.path("audio_feat.npz"),
        loud=feats["loud"], flux=feats["flux"], pitch=feats["pitch"], vad=vad,
    )
    write_json(ctx.path("vad_spans.json"), vad_spans)


def lang_mode(ctx: Ctx) -> str:
    m = ctx.payload.get("lang_mode") or "ko"
    return "auto" if m == "auto" else "ko"


@stage("말 알아듣기 (전체)")
def s_speech_full(ctx: Ctx):
    meta = read_json(ctx.path("transcript_meta.json"), {})
    lm = lang_mode(ctx)
    if meta.get("mode") == "full" and meta.get("lang_mode", "ko") == lm and ctx.path("transcript.json").exists():
        return
    segs = transcribe.transcribe(str(ctx.path("audio.wav")), ctx.project["duration"], ctx.profile,
                                 ctx.progress, ctx.should_stop, model=ctx.model(), hotwords=hotwords(ctx), lang_mode=lm)
    write_json(ctx.path("transcript.json"), segs)
    write_json(ctx.path("transcript_meta.json"), {"mode": "full", "lang_mode": lm, "covered": [[0, ctx.project["duration"]]]})


@stage("채팅·후원 읽기")
def s_events(ctx: Ctx):
    dur = ctx.project["duration"]
    # 채팅 파일이 비어 있으면 1) 영상 옆 동반 채팅 파일 자동 탐지 → 2) 킥 VOD 공개 API 자동 수집 시도
    chat_p = ctx.project.get("chat_path")
    if not chat_p:
        comp = fetcher.find_companion_chat(ctx.project.get("video_path"))
        if comp:
            chat_p = comp
            db.update_project(ctx.pid, chat_path=comp)
            ctx.project["chat_path"] = comp
            log.info("동반 채팅 파일 자동 감지: %s", comp)
        else:
            kick_cache = ctx.path("kick_chat.json")
            uuid = fetcher.extract_kick_uuid(ctx.project.get("source_url")) or fetcher.extract_kick_uuid(ctx.project.get("video_path"))
            if uuid:
                if kick_cache.exists() and kick_cache.stat().st_size > 10:
                    chat_p = str(kick_cache)
                else:
                    got = fetcher.fetch_kick_chat(uuid, kick_cache, should_stop=ctx.should_stop)
                    if got:
                        chat_p = str(got)
    for key, label, name in (("chat_path", "채팅", "chat.json"), ("donation_path", "후원", "donations.json")):
        p = chat_p if key == "chat_path" else ctx.project.get(key)
        target = ctx.path(name)
        if p:
            try:
                ev = importers.load_events(p, ctx.project.get("started_at"), dur, label)
                write_json(target, ev)
                log.info("%s %d건 읽음", label, len(ev))
            except Exception as e:
                # 자동 수집한 채팅이 실패해도 수동 지정이 아니면 분석을 멈추지 않음
                if key == "chat_path" and not ctx.project.get("chat_path"):
                    log.info("자동 킥 채팅 읽기 건너뜀: %s", e)
                    target.unlink(missing_ok=True)
                else:
                    raise
        else:
            target.unlink(missing_ok=True)


def inputs(ctx: Ctx):
    feat_path = ctx.path("audio_feat.npz")
    audio_feat = None
    loud = None
    if feat_path.exists():
        with np.load(feat_path) as data:
            audio_feat = {k: data[k].copy() for k in ("loud", "flux", "pitch", "vad") if k in data}
        loud = audio_feat.get("loud")
    elif ctx.path("loud.npy").exists():
        loud = np.load(ctx.path("loud.npy"))
    segs = read_json(ctx.path("transcript.json"), []) if speech_mode(ctx) != "off" else []
    chat = read_json(ctx.path("chat.json"))
    dons = read_json(ctx.path("donations.json"))
    kws = analyze.DEFAULT_KEYWORDS + [k.strip() for k in (ctx.project.get("keywords") or "").split(",") if k.strip()]
    return loud, audio_feat, segs, chat, dons, kws


def _chat_lead_for(dur: float, loud, audio_feat, chat) -> tuple[int, int] | None:
    if not chat or (audio_feat is None and (loud is None or not len(loud))):
        return None
    tmp_sig = analyze.build_signals(dur, loud, None, None, None, [], audio_feat=audio_feat)
    return analyze.estimate_chat_lag(chat, tmp_sig["audio"]) if "audio" in tmp_sig else None


@stage("1차 고르기")
def s_prescore(ctx: Ctx):
    """말 없이 소리·채팅·후원으로만 후보를 넉넉히 고르고, 말을 알아들을 구간을 정합니다."""
    dur = ctx.project["duration"]
    loud, audio_feat, _segs, chat, dons, kws = inputs(ctx)
    lead = _chat_lead_for(dur, loud, audio_feat, chat)
    sig = analyze.build_signals(dur, loud, None, chat, dons, kws, audio_feat=audio_feat, chat_lead=lead)
    weights = learner.active_weights(analyze.WEIGHTS)
    score = analyze.combine(sig, weights)
    wins = []
    for kind in ("short", "highlight"):
        for c in analyze.pick_candidates(score, sig, dur, [], kind, extra=2.0):
            wins.append((max(0.0, c["start"] - 8), min(dur, c["end"] + 8)))
    write_json(ctx.path("windows.json"), transcribe.merge(wins))


@stage("후보 구간만 말 알아듣기")
def s_speech_fast(ctx: Ctx):
    wins = [tuple(w) for w in read_json(ctx.path("windows.json"), [])]
    meta = read_json(ctx.path("transcript_meta.json"), {})
    lm = lang_mode(ctx)
    same_lang = meta.get("lang_mode", "ko") == lm
    have = read_json(ctx.path("transcript.json"), []) if (meta and same_lang) else []
    covered = [tuple(c) for c in meta.get("covered", [])] if same_lang else []
    todo = transcribe.subtract(wins, covered)  # 전에 알아들은 구간은 다시 안 합니다
    log.info("말 알아듣기(%s): 구간 %d개 · %.0f초 (전에 한 것 %d개 재사용)", lm, len(todo), sum(b - a for a, b in todo), len(covered))
    if todo:
        new = transcribe.transcribe_windows(str(ctx.path("audio.wav")), todo, ctx.profile, ctx.progress,
                                            ctx.should_stop, model=ctx.model(), hotwords=hotwords(ctx), lang_mode=lm)
        have = sorted(have + new, key=lambda s: s["start"])
        covered = transcribe.merge(covered + todo, gap=0)
    write_json(ctx.path("transcript.json"), have)
    write_json(ctx.path("transcript_meta.json"), {"mode": meta.get("mode") if (meta.get("mode") == "full" and same_lang) else "fast",
                                                  "lang_mode": lm, "covered": [list(c) for c in covered]})


@stage("하이라이트 고르기")
def s_score(ctx: Ctx):
    dur = ctx.project["duration"]
    loud, audio_feat, segs, chat, dons, kws = inputs(ctx)
    lead = _chat_lead_for(dur, loud, audio_feat, chat)
    sig = analyze.build_signals(dur, loud, segs, chat, dons, kws, audio_feat=audio_feat, chat_lead=lead)
    weights = learner.active_weights(analyze.WEIGHTS)
    prefs = learner.get_prefs()
    shapes = learner.active_shapes(prefs)
    vad_spans = read_json(ctx.path("vad_spans.json"), [])
    score = analyze.combine(sig, weights)

    mode = speech_mode(ctx)
    if mode == "fast":
        # 말을 알아들은 구간 안에서만 고릅니다 — 밖에서 고르면 자막이 비어 있게 됩니다
        mask = np.zeros_like(score)
        for a, b in read_json(ctx.path("windows.json"), []):
            mask[int(a): int(b) + 1] = 1
        if mask.any():
            score = score * mask

    corr = db.corrections()
    div = bool(prefs.get("diversity", True))
    # 오디오/비주얼 AI 로 2차 정밀 재정렬을 하기 위해 후보를 1.4배 넉넉히 뽑은 뒤 상위 count 개만 남깁니다
    want_ai = prefs.get("audio_ai", "auto") != "off"
    want_vis = prefs.get("vision_ai", "auto") != "off"
    pool_extra = 1.4 if (want_ai or want_vis) else 1.0
    shorts = analyze.pick_candidates(score, sig, dur, segs, "short", extra=pool_extra, shapes=shapes, vad_spans=vad_spans, diversity=div)
    hls = analyze.pick_candidates(score, sig, dur, segs, "highlight", extra=pool_extra, shapes=shapes, vad_spans=vad_spans, diversity=div)
    items = shorts + hls

    # 1) YAMNet 오디오 이벤트 AI — 최악 사양(Tier 0)부터 기본 ON (웃음·환호·BGM 경고·1024차원 취향 임베딩)
    audio_ai_used = False
    if want_ai and items and ctx.path("audio.wav").exists():
        ai_res, audio_ai_used = audio_ai.analyze_candidates(str(ctx.path("audio.wav")), items)
        if audio_ai_used:
            proto = learner.load_audio_prototype()
            emb_map: dict[str, np.ndarray] = {}
            for it, r in zip(items, ai_res):
                if not r:
                    continue
                if r["laugh"] >= 0.15:
                    it["reasons"]["laugh"] = r["laugh"]
                if r["excite"] >= 0.15:
                    it["reasons"]["excite"] = r["excite"]
                if r["bgm_warn"]:
                    it["reasons"]["bgm_warn"] = 1
                mult = 1.0
                if prefs.get("laugh_boost", True):
                    mult += 0.14 * r["laugh"] + 0.10 * r["excite"]
                if prefs.get("bgm_penalty", True) and r["bgm_warn"]:
                    mult *= 0.85
                if r.get("embedding") is not None:
                    emb_map[f"k_{it['kind']}_{int(round(float(it['peak'])))}"] = r["embedding"]
                    if proto is not None:
                        sim = max(0.0, audio_ai.cosine_sim(r["embedding"], proto))
                        if sim >= 0.25:
                            it["reasons"]["taste"] = round(sim, 3)
                            mult += 0.12 * sim
                it["score"] = round(float(it["score"]) * mult, 4)
            if emb_map:
                np.savez_compressed(ctx.path("audio_emb.npz"), **emb_map)

    # 2) YuNet 얼굴 자동 추적 + 화면 움직임 + CLIP ViT-B/32 시각 의미 AI — 최악 사양(Tier 0)부터 기본 ON
    want_clip = prefs.get("clip_ai", "auto") != "off"
    vision_ai_used = False
    clip_ai_used = False
    clip_embs_by_id: dict[int, np.ndarray] = {}
    v_path = ctx.project.get("video_path") or ""
    if (want_vis or want_clip) and items and v_path:
        vis_res, face_used, clip_ai_used = vision_ai.analyze_candidates(
            v_path, items, int(ctx.project.get("width") or 0), int(ctx.project.get("height") or 0),
            use_face=want_vis, use_clip=want_clip, max_frames=6,
        )
        vision_ai_used = bool(vis_res)
        vis_proto = learner.load_visual_prototype() if clip_ai_used else None
        vis_emb_map: dict[str, np.ndarray] = {}
        for it, vr in zip(items, vis_res):
            v_score = max(vr["motion"], vr["semantic_change"])
            if v_score >= 0.15:
                it["reasons"]["visual"] = round(v_score, 3)
                # 장면 의미 급변(CLIP) + 움직임 결합 가점
                it["score"] = round(float(it["score"]) * (1.0 + 0.08 * vr["motion"] + 0.10 * vr["semantic_change"]), 4)
            if vr.get("clip_emb") is not None:
                clip_embs_by_id[id(it)] = vr["clip_emb"]
                vis_emb_map[f"k_{it['kind']}_{int(round(float(it['peak'])))}"] = vr["clip_emb"]
                if vis_proto is not None:
                    vsim = max(0.0, clip_ai.cosine_sim(vr["clip_emb"], vis_proto))
                    if vsim >= 0.25:
                        it["reasons"]["taste"] = round(max(float(it["reasons"].get("taste", 0)), vsim), 3)
                        it["score"] = round(float(it["score"]) * (1.0 + 0.10 * vsim), 4)
            if want_vis and it["kind"] == "short" and vr["crop_x"] is not None:
                it["crop_x"] = vr["crop_x"]
                it["reasons"]["face_crop"] = 1
            else:
                it.setdefault("crop_x", 0.5)
        if vis_emb_map:
            np.savez_compressed(ctx.path("visual_emb.npz"), **vis_emb_map)
    else:
        for it in items:
            it["crop_x"] = 0.5

    # 3) AI '재미 심사위원' — 대사 밀도·환각·단순 후원/전파 멘트 탈락 & 타겟 장르(야방·유흥/여행/토크) 에피소드 우대
    fun_llm_used = False
    genre = str(ctx.payload.get("genre") or prefs.get("genre") or "nightlife")
    if items and segs:
        fun_llm_used = llm.judge_candidates(items, segs, corr, genre=genre)

    # AI 정밀 채점 후 종류별 상위 count 개 확정 (CLIP 임베딩이 있으면 시각 MMR 다양성 적용)
    reordered = []
    for kind in ("short", "highlight"):
        grp_all = sorted([x for x in items if x["kind"] == kind], key=lambda x: -x["score"])
        if div and clip_embs_by_id:
            grp = clip_ai.visual_mmr_rerank(grp_all, clip_embs_by_id, shapes[kind]["count"])
        else:
            grp = grp_all[: shapes[kind]["count"]]
        pick_n = shapes[kind]["pick"]
        for rk, x in enumerate(grp, 1):
            x["rank"] = rk
            x["picked"] = 1 if rk <= pick_n else 0
        reordered.extend(grp)
    items = reordered

    for it in items:
        it.setdefault("crop_x", 0.5)
        it["text"] = captions.apply_corrections(it["text"], corr)
        if not (it.get("title") or "").strip():
            it["title"] = captions.auto_title(it, captions.lines_for(it, segs, corr))
    db.replace_candidates(ctx.pid, items)

    def down(x):  # 화면의 타임라인용 — 10초에 하나씩
        k = 10
        m = len(x) // k * k
        return np.round(x[:m].reshape(-1, k).max(axis=1), 3).tolist() if m else []
    write_json(ctx.path("timeline.json"), {
        "step": 10, "total": down(analyze.combine(sig, weights)), "signals": {k: down(v) for k, v in sig.items()},
        "speech_mode": mode, "windows": read_json(ctx.path("windows.json"), []) if mode == "fast" else [],
        "weights": weights, "chat_lead": list(lead) if lead else list(analyze.DEFAULT_CHAT_LEAD),
        "chat_lead_auto": lead is not None, "ai_tier": ctx.profile.ai_tier,
        "audio_ai_used": audio_ai_used, "vision_ai_used": vision_ai_used, "clip_ai_used": clip_ai_used,
        "fun_llm_used": fun_llm_used,
    })
    if not items:
        raise UnicutError("하이라이트 후보를 찾지 못했습니다.", "영상이 너무 짧거나(1분 이하) 소리가 거의 없습니다.")


def fingerprint(path: str) -> dict:
    st = Path(path).stat()
    return {"path": str(Path(path).resolve()), "size": st.st_size, "mtime": int(st.st_mtime)}


def drop_unsynced_audio(ctx: Ctx):
    """예전 버전이 만든, 영상보다 짧은 소리 파일(자막이 밀리던 원인)은 버리고 새로 뽑습니다."""
    wav, info = ctx.path("audio.wav"), read_json(ctx.path("probe.json"))
    if not wav.exists() or not info or ctx.path("audio_sync.json").exists():
        return
    try:
        with wave.open(str(wav), "rb") as w:
            gap = float(info["duration"]) - w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, OSError, KeyError):
        gap = 99.0
    if abs(gap) < 0.25:
        return
    log.info("소리 파일이 영상과 %.2f초 어긋나 있어 다시 뽑습니다.", gap)
    for name in ("audio.wav", "loud.npy", "audio_feat.npz", "vad_spans.json", "audio_emb.npz",
                 "transcript.json", "transcript_meta.json", "windows.json"):
        ctx.path(name).unlink(missing_ok=True)


def reuse_previous(ctx: Ctx):
    """같은 영상을 다시 분석할 때(키워드·채팅 파일만 바꾼 경우) 무거운 단계는 건너뜁니다."""
    fp_file = ctx.path("source.json")
    try:
        now_fp = fingerprint(ctx.project["video_path"])
    except OSError:
        return
    if ctx.payload.get("force") or read_json(fp_file) != now_fp:
        for name in ("audio.wav", "loud.npy", "audio_feat.npz", "vad_spans.json", "audio_emb.npz", "visual_emb.npz",
                     "transcript.json", "transcript_meta.json", "preview.mp4", "probe.json"):
            ctx.path(name).unlink(missing_ok=True)
        write_json(fp_file, now_fp)
        return
    drop_unsynced_audio(ctx)
    for key, name in (("probe", "probe.json"), ("audio", "audio.wav"), ("loud", "loud.npy")):
        if ctx.path(name).exists() and key not in ctx.done:
            ctx.done.append(key)
    info = read_json(ctx.path("probe.json"))
    if info and (browser_can_play(info) or ctx.path("preview.mp4").exists()) and "preview" not in ctx.done:
        ctx.done.append("preview")


def _auto_learn():
    """버튼 없이도 분석·내보내기 직전에 쌓인 선택 기록으로 자동 학습합니다 (0.05초)."""
    try:
        learner.fit_from_db(analyze.WEIGHTS)
    except Exception as e:
        log.info("자동 학습 건너뜀: %s", e)


def run_analyze(ctx: Ctx):
    _auto_learn()
    mode = speech_mode(ctx)
    plan = [("probe", 1), ("preview", 10), ("audio", 6), ("loud", 2), ("events", 1)]
    if mode == "full":
        plan += [("speech_full", 75)]
    elif mode == "fast":
        plan += [("prescore", 1), ("speech_fast", 30)]
    plan += [("score", 2)]
    ctx.set_plan(plan)
    db.update_project(ctx.pid, status="analyzing")
    reuse_previous(ctx)

    # 채팅·후원·키워드·사전은 바뀔 수 있으니 가벼운 단계는 매번 다시 합니다
    ctx.done = [d for d in ctx.done if d not in ("events", "prescore", "speech_fast", "score")]

    step(ctx, "probe", "영상 확인", s_probe)
    ctx.project = db.get_project(ctx.pid)
    step(ctx, "preview", "미리보기 영상 만들기", s_preview)
    step(ctx, "audio", "소리 꺼내기", s_audio)
    step(ctx, "loud", "소리 분석", s_loud)
    step(ctx, "events", "채팅·후원 읽기", s_events)
    if mode == "full":
        step(ctx, "speech_full", "말 알아듣기 (전체)", s_speech_full)
    elif mode == "fast":
        step(ctx, "prescore", "1차 고르기", s_prescore)
        step(ctx, "speech_fast", "후보 구간만 말 알아듣기", s_speech_fast)
    step(ctx, "score", "하이라이트 고르기", s_score)
    db.update_project(ctx.pid, status="ready")
    if ctx.payload.get("auto_render"):
        log.info("원클릭 풀코스: 상위 쇼츠 + 시네마 썸네일 자동 내보내기 대기열 등록")
        db.enqueue(ctx.pid, "render", {
            "shorts": True, "highlight": False, "subtitles_short": True,
            "short_style": "variety", "short_layout": "crop", "short_font": "blackhansans",
            "short_color": "warm", "short_title_bar": True, "short_callout": True,
            "short_zoom": True, "short_sfx": True, "short_jumpcut": True, "thumbnails": True,
        })


# ---------------------------------------------------------------------------
# 내보내기
# ---------------------------------------------------------------------------
def run_render(ctx: Ctx):
    _auto_learn()
    p = ctx.project
    src = str(file_must_exist(p["video_path"], "영상"))
    segs = read_json(ctx.path("transcript.json"), [])
    corr = db.corrections()
    out_dir = Path(p.get("out_dir") or (OUTPUT_DIR / render.safe_name(p["name"])))
    out_dir.mkdir(parents=True, exist_ok=True)
    want_shorts = ctx.payload.get("shorts", True)
    want_hl = ctx.payload.get("highlight", True)
    shorts = [c for c in db.candidates(ctx.pid, "short") if c["picked"]] if want_shorts else []
    hls = sorted([c for c in db.candidates(ctx.pid, "highlight") if c["picked"]], key=lambda c: c["start"]) if want_hl else []
    if not shorts and not hls:
        raise UnicutError("내보낼 구간이 없습니다.", "후보에서 '넣기' 를 하나 이상 골라주세요.")

    plan = [(f"short:{c['id']}", c["end"] - c["start"]) for c in shorts]
    plan += [(f"part:{c['id']}", c["end"] - c["start"]) for c in hls]
    if hls:
        plan.append(("concat", 5))
    ctx.set_plan(plan)
    db.update_project(ctx.pid, status="rendering")

    # 편집 프로그램(Premiere Pro / DaVinci Resolve)용 XML 을 먼저 저장 (outputs 목록에서 최신 영상이 맨 위에 오도록)
    try:
        xml_path = out_dir / "편집용_타임라인.xml"
        export_xml.write_xmeml(xml_path, p, shorts + hls)
        db.add_output(ctx.pid, ctx.job["id"], "xml", str(xml_path))
    except Exception as e:
        log.info("편집용 XML 저장 건너뜀: %s", e)

    vad_spans = read_json(ctx.path("vad_spans.json"), [])
    short_style = str(ctx.payload.get("short_style") or "variety")
    short_layout = str(ctx.payload.get("short_layout") or "crop")
    short_title_bar = bool(ctx.payload.get("short_title_bar", True))
    short_hook = bool(ctx.payload.get("short_hook", False))
    short_jumpcut = bool(ctx.payload.get("short_jumpcut", True))
    short_color = str(ctx.payload.get("short_color") or "warm")
    short_zoom = bool(ctx.payload.get("short_zoom", True))
    short_callout = bool(ctx.payload.get("short_callout", True))
    short_sfx = bool(ctx.payload.get("short_sfx", True))
    short_bgm = str(ctx.payload.get("short_bgm") or "").strip()
    short_font = str(ctx.payload.get("short_font") or "blackhansans").strip()
    short_bgm_id = str(ctx.payload.get("short_bgm_id") or "").strip()
    make_thumbs = bool(ctx.payload.get("thumbnails", True))

    for i, c in enumerate(shorts, 1):
        name = out_dir / f"쇼츠_{i:02d}_{render.clock(c['start'])}.mp4"
        lines = captions.lines_for(c, segs, corr)

        @stage(f"쇼츠 {i}/{len(shorts)}")
        def one(ctx_, c=c, name=name, lines=lines):
            render.render_short(
                src, c, lines, p["width"], p["height"], name, ctx_.work, ctx_.profile,
                bool(ctx_.payload.get("subtitles_short", True)), ctx_.progress, ctx_.should_stop,
                style=short_style, layout=short_layout, title_bar=short_title_bar,
                hook=short_hook, jumpcut=short_jumpcut, vad_spans=vad_spans,
                color_look=short_color, peak_zoom=short_zoom, callout_on=short_callout,
                use_sfx=short_sfx, bgm_path=short_bgm, font_id=short_font, bgm_id=short_bgm_id,
            )
            if make_thumbs:
                try:
                    th_path = name.with_name(name.stem + "_썸네일.jpg")
                    th_title = captions.auto_title(c, lines, max_len=20)
                    thumbnail.render_thumbnail(
                        src, th_path, ctx_.work, th_title,
                        float(c["start"]), float(c["peak"]), float(c["end"]),
                        src_w=int(p["width"] or 1920), src_h=int(p["height"] or 1080),
                        crop_x=float(c.get("crop_x", 0.5)), vertical=True,
                        badge=thumbnail.badge_for(c), font_id=short_font,
                    )
                    db.add_output(ctx_.pid, ctx_.job["id"], "thumb", str(th_path))
                except Exception as e:
                    log.info("쇼츠 썸네일 생성 건너뜀: %s", e)
            db.add_output(ctx_.pid, ctx_.job["id"], "short", str(name))
        step(ctx, f"short:{c['id']}", f"쇼츠 만들기 {i}/{len(shorts)}", one)

    parts, all_rel, offset = [], [], 0.0
    for i, c in enumerate(hls, 1):
        part = ctx.path(f"part_{c['id']}.mp4")
        parts.append(part)
        lines = captions.lines_for(c, segs, corr)
        all_rel += [(s + offset, e + offset, t) for s, e, t in captions.relative(lines, c["start"])]
        offset += c["end"] - c["start"]

        @stage(f"하이라이트 조각 {i}/{len(hls)}")
        def one(ctx_, c=c, part=part, lines=lines):
            render.render_part(src, c, lines, part, ctx_.work, ctx_.profile,
                               bool(ctx_.payload.get("subtitles_highlight", False)), ctx_.progress, ctx_.should_stop)
        step(ctx, f"part:{c['id']}", f"하이라이트 조각 {i}/{len(hls)}", one)

    if hls:
        final = out_dir / "하이라이트_모음.mp4"

        @stage("하이라이트 이어 붙이기")
        def cat(ctx_):
            render.concat(parts, final, ctx_.work, offset, ctx_.progress, ctx_.should_stop)
            if all_rel:
                captions.write_srt(final.with_suffix(".srt"), all_rel)
            db.add_output(ctx_.pid, ctx_.job["id"], "highlight", str(final))
            if make_thumbs and hls:
                try:
                    top_hl = max(hls, key=lambda x: float(x.get("score") or 0))
                    th_path = out_dir / "하이라이트_썸네일.jpg"
                    th_title = captions.auto_title(top_hl, captions.lines_for(top_hl, segs, corr), max_len=22)
                    thumbnail.render_thumbnail(
                        src, th_path, ctx_.work, th_title,
                        float(top_hl["start"]), float(top_hl["peak"]), float(top_hl["end"]),
                        src_w=int(p["width"] or 1920), src_h=int(p["height"] or 1080),
                        crop_x=0.5, vertical=False, badge=thumbnail.badge_for(top_hl), font_id=short_font,
                    )
                    db.add_output(ctx_.pid, ctx_.job["id"], "thumb", str(th_path))
                except Exception as e:
                    log.info("하이라이트 썸네일 생성 건너뜀: %s", e)
            for x in parts:  # 다 이어 붙였으면 조각은 지웁니다 (디스크 아끼기)
                x.unlink(missing_ok=True)
        step(ctx, "concat", "하이라이트 이어 붙이기", cat)

    db.update_project(ctx.pid, status="done")


# ---------------------------------------------------------------------------
# 주소로 받기 → 끝나면 분석을 대기열에 넣음
# ---------------------------------------------------------------------------
def run_download(ctx: Ctx):
    url = ctx.payload.get("url") or ctx.project.get("source_url")
    if not url:
        raise UnicutError("받을 주소가 없습니다.")
    out_dir = Path(db.get_setting("download_dir") or DOWNLOAD_DIR)
    ctx.set_plan([("download", 1)])
    db.update_project(ctx.pid, status="downloading")

    @stage("다시보기 받기")
    def get(ctx_):
        meta = fetcher.download(url, out_dir, ctx_.progress, ctx_.should_stop)
        changes = {"video_path": meta["path"]}
        if ctx_.project.get("name", "").startswith("받는 중"):
            changes["name"] = meta["title"][:60]
        if meta.get("started_at") and not ctx_.project.get("started_at"):
            changes["started_at"] = meta["started_at"]  # 채팅·후원 기록을 맞출 기준이 저절로 들어감
        db.update_project(ctx_.pid, **changes)
    step(ctx, "download", "다시보기 받기", get)
    db.update_project(ctx.pid, status="new")
    db.enqueue(ctx.pid, "analyze", {"speech_mode": ctx.payload.get("speech_mode", "auto"),
                                    "lang_mode": ctx.payload.get("lang_mode", "ko"),
                                    "auto_render": bool(ctx.payload.get("auto_render", False))})


def run_job(job: dict) -> None:
    try:
        ctx = Ctx(job)
    except UnicutError as e:
        db.update_job(job["id"], status="failed", error=e.to_dict())
        return
    try:
        if job["kind"] == "analyze":
            run_analyze(ctx)
        elif job["kind"] == "render":
            run_render(ctx)
        elif job["kind"] == "download":
            run_download(ctx)
        else:
            raise UnicutError(f"모르는 작업 종류: {job['kind']}")
        db.update_job(job["id"], status="done", progress=1.0, stage="끝", error=None)
    except Cancelled:
        db.update_job(job["id"], status="cancelled", stage="멈춤")
        db.update_project(ctx.pid, status={"render": "ready", "download": "failed"}.get(job["kind"], "new"))
    except UnicutError as e:
        db.update_job(job["id"], status="failed", error=e.to_dict())
        db.update_project(ctx.pid, status="failed")
