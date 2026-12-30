"""선택형 로컬 LLM · 비전 LLM (Ollama) 연동 — 화면+자막을 보고 기승전결 제목 3개 & 컷 경계 추천.

원칙
  - 100% 이 PC 안의 로컬 Ollama(http://127.0.0.1:11434)만 부릅니다. 영상·자막을 외부로 보내지 않습니다.
  - 비전 모델(qwen2.5vl, gemma3, llava, minicpm-v 등)이 설치돼 있으면 대표 프레임 3장을 함께 보내
    실제 화면(표정·장소·상황) + 자막을 동시에 보고 제목과 구간을 제안합니다.
  - 비전 모델이 없으면 텍스트 LLM → Ollama 가 없으면 규칙 기반 제목 3개로 3단 안전 폴백합니다.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

from . import captions, rubric, transcribe
from .aspects import log
from .hardware import NO_WINDOW, ffmpeg_path

OLLAMA_HOST = os.environ.get("UNICUT_OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
VISION_MODELS = ("qwen2.5vl", "qwen2-vl", "gemma3", "minicpm-v", "llama3.2-vision", "llava", "moondream")
PREFERRED_MODELS = ("qwen2.5", "exaone", "gemma3", "gemma2", "llama3", "mistral")

# 재미없는 방송 진행·후원 안내·기술 점검 멘트 (스토리 없이 이런 말만 반복되면 감점)
_BORING_META_WORDS = (
    "쏘셔야", "별풍", "몇 개를", "몇 갠데요", "전파가", "시청해 주셔서", "시청해주셔서",
    "구독", "좋아요", "알림 설정", "후원 감사", "도네", "버퍼링", "렉 걸", "화질",
    "음량", "마이크 테스트", "방송 켰", "방종", "들리시나요", "화면 보이나",
)


def detect_ollama(timeout: float = 1.5) -> dict:
    """로컬 Ollama 실행 여부, 텍스트 모델, 비전(화면 이해) 모델 목록을 확인합니다."""
    if os.environ.get("UNICUT_OFFLINE"):
        return {"available": False, "models": [], "recommended": None, "vision_model": None}
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags", headers={"User-Agent": "unicut-llm"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        models = [m.get("name", "") for m in (data.get("models") or []) if m.get("name")]
        vis = None
        for pref in VISION_MODELS:
            for m in models:
                if pref in m.lower():
                    vis = m
                    break
            if vis:
                break
        rec = vis
        if not rec:
            for pref in PREFERRED_MODELS:
                for m in models:
                    if pref in m.lower():
                        rec = m
                        break
                if rec:
                    break
        if not rec and models:
            rec = models[0]
        return {"available": bool(models), "models": models, "recommended": rec, "vision_model": vis}
    except Exception:
        return {"available": False, "models": [], "recommended": None, "vision_model": None}


def _extract_jpeg_frames_b64(video_path: str, start: float, peak: float, end: float) -> list[str]:
    """후보 구간의 시작·봉우리·끝 대표 3프레임을 384px JPEG base64 로 뽑습니다 (메모리 초경량)."""
    if not video_path or not Path(video_path).is_file():
        return []
    pts = [
        max(0.0, start + (end - start) * 0.15),
        max(0.0, min(end, peak)),
        max(0.0, start + (end - start) * 0.85),
    ]
    out: list[str] = []
    for t in pts:
        try:
            r = subprocess.run(
                [
                    ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                    "-ss", f"{t:.2f}", "-i", str(Path(video_path).resolve()),
                    "-vf", "scale=384:-2", "-frames:v", "1",
                    "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "6", "pipe:1",
                ],
                capture_output=True, timeout=10, creationflags=NO_WINDOW,
            )
            if r.returncode == 0 and len(r.stdout) > 500:
                out.append(base64.b64encode(r.stdout).decode("ascii"))
        except Exception:
            continue
    return out


def _fallback_titles(cand: dict, lines: list[dict]) -> list[str]:
    """Ollama 가 없을 때도 바로 쓸 수 있는 유튜브 예능·브이로그 쇼츠 스타일 제목 3개."""
    base = captions.auto_title(cand, lines, max_len=20)
    reasons = cand.get("reasons") or {}
    out = [base]
    if reasons.get("laugh", 0) >= 0.3:
        out.append("현장 웃음 폭발한 레전드 순간")
    elif reasons.get("donation", 0) >= 0.35:
        out.append("후원 터지고 분위기 뒤집힌 장면")
    elif reasons.get("chat", 0) >= 0.35:
        out.append("채팅창 난리 난 역대급 리액션")
    else:
        out.append("이 장면 보고 안 웃으면 인정")
    out.append(f"결국 터져버린 상황 ({int(round(float(cand['end']) - float(cand['start'])))}초)")
    seen, uniq = set(), []
    for t in out:
        t = t.strip()[:24]
        if t and t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq[:3]


def _extract_json(text: str) -> dict | None:
    m = re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def suggest_titles_and_story(
    cand: dict,
    lines: list[dict],
    model: str | None = None,
    video_path: str = "",
    timeout: float = 25.0,
) -> dict:
    """로컬 Ollama(비전 모델 우선)로 쇼츠 제목 3개 + 기승전결 추천 구간을 제안합니다."""
    info = detect_ollama(timeout=1.5)
    use_model = model or info.get("vision_model") or info.get("recommended")
    if not info["available"] or not use_model:
        return {
            "source": "rule",
            "model": None,
            "used_vision": False,
            "titles": _fallback_titles(cand, lines),
            "suggested_start": cand["start"],
            "suggested_end": cand["end"],
        }

    is_vision = any(v in use_model.lower() for v in VISION_MODELS)
    images_b64 = _extract_jpeg_frames_b64(video_path, float(cand["start"]), float(cand["peak"]), float(cand["end"])) if is_vision else []

    transcript = "\n".join(f"[{ln['start']:.1f}~{ln['end']:.1f}s] {ln['text']}" for ln in (lines or [])[:25])
    if not transcript.strip():
        transcript = (cand.get("text") or "").strip() or "(대사 없음)"

    prompt = (
        "너는 한국 유튜브 쇼츠(예능·브이로그·야방 스타일) 전문 편집자다.\n"
        f"현재 후보 구간: {cand['start']:.1f}초 ~ {cand['end']:.1f}초 (봉우리 {cand['peak']:.1f}초)\n"
        + ("첨부된 3장의 영상 프레임(표정·장소·상황)과 아래 자막을 함께 보고 반드시 JSON 으로만 답해라.\n" if images_b64
           else "아래 자막을 보고 반드시 JSON 으로만 답해라.\n")
        + "- titles: 클릭하고 싶은 20자 이내 한국어 쇼츠 제목 3개 배열 (이모지 금지; 1개는 'OO 처음 본 현지인 반응ㅋㅋ'·'솔직히 나만 그런 거 아니잖아' 같은 친근한 일상 공감/반응 스타일 포함)\n"
        "- start: 이야기가 자연스럽게 시작하는 초 (숫자)\n"
        "- end: 리액션/결론이 깔끔히 닫히는 초 (숫자)\n"
        f"자막:\n{transcript}\n"
        '응답 형식: {"titles":["제목1","제목2","제목3"],"start":10.0,"end":35.0}'
    )
    body = {
        "model": use_model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.4},
    }
    if images_b64:
        body["images"] = images_b64

    try:
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "unicut-llm"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.load(r)
        parsed = _extract_json(resp.get("response", ""))
        if not parsed:
            raise ValueError("JSON 파싱 실패")
        raw_titles = [str(x).strip()[:24] for x in (parsed.get("titles") or []) if str(x).strip()]
        titles = raw_titles[:3] if raw_titles else _fallback_titles(cand, lines)
        s = float(parsed.get("start", cand["start"]))
        e = float(parsed.get("end", cand["end"]))
        if not (cand["start"] - 10 <= s < e <= cand["end"] + 10 and 5 <= e - s <= 59):
            s, e = float(cand["start"]), float(cand["end"])
        return {
            "source": "ollama_vision" if images_b64 else "ollama",
            "model": use_model,
            "used_vision": bool(images_b64),
            "titles": titles,
            "suggested_start": round(s, 1),
            "suggested_end": round(e, 1),
        }
    except Exception as e:
        log.info("로컬 Ollama 호출 실패 (규칙 추천으로 폴백): %s", e)
        return {
            "source": "rule",
            "model": None,
            "used_vision": False,
            "titles": _fallback_titles(cand, lines),
            "suggested_start": cand["start"],
            "suggested_end": cand["end"],
        }


# 장르별 재미 타겟 키워드 (야방·유흥·텐션 / 여행·일상 / 토크·썰)
GENRE_KEYWORDS = {
    "nightlife": (
        "여자", "이쁘", "예쁘", "미인", "헌팅", "번호", "술", "잔수", "클럽", "출근",
        "가게", "사장", "월급", "설레", "질투", "고백", "반전", "충격", "사기", "경찰",
        "밤거리", "로컬", "커플", "컨트롤", "부채질", "현금", "기름기",
    ),
    "vlog": (
        "맛집", "야시장", "호텔", "숙소", "공항", "택시", "가격", "얼마", "귀엽",
        "개냥이", "고양이", "날씨", "현지", "비타민", "약국", "추워", "이온몰",
    ),
    "talk": (
        "레전드", "클러치", "역전", "찢었", "미쳤", "실화", "대박", "반전", "소름", "충격",
    ),
}


def rule_fun_score(cand: dict, lines: list[dict], genre: str = "nightlife") -> tuple[float, str]:
    """규칙 기반 1차 재미 심사위원 (0~10점, 사유). Ollama 가 없어도 0.01초 만에 동작합니다.

    - 대사 거의 없는 멍 때리는 구간, Whisper 환각·반복 헛소리, 단순 후원 유도/전파 점검 멘트를 과감히 감점
    - 질문·답변 티키타카, 감탄/리액션, 구체적 에피소드, 웃음/채팅 폭발 구간을 강하게 우대
    """
    dur = max(1.0, float(cand.get("end", 0)) - float(cand.get("start", 0)))
    texts = [(ln.get("text") or "").strip() for ln in (lines or []) if (ln.get("text") or "").strip()]
    full_text = " ".join(texts) if texts else (cand.get("text") or "").strip()
    compact = re.sub(r"\s+", "", full_text)

    if not compact:
        # 대사가 전혀 없는 순수 무음/거리 소음 (채팅·후원 폭발이 없으면 탈락급)
        r = cand.get("reasons") or {}
        if r.get("chat", 0) >= 0.5 or r.get("donation", 0) >= 0.5 or r.get("laugh", 0) >= 0.5:
            return 5.5, "무대사·현장반응"
        return 1.5, "대사 없음"

    # 1) 환각/반복 헛소리 비율 검사
    bad_cnt = sum(1 for t in texts if transcribe.is_hallucination(t))
    if transcribe.is_hallucination(full_text) or (texts and bad_cnt / len(texts) >= 0.4):
        return 1.0, "인식 환각/반복"

    score = 5.0
    # 2) 대사 밀도 (30초짜리인데 20자 미만이면 대부분 멍 때리는 구간)
    chars_per_10s = len(compact) / (dur / 10.0)
    if len(compact) < 18 and dur >= 18:
        score -= 2.8
        reason = "대사 부족"
    elif chars_per_10s < 10:
        score -= 1.6
        reason = "공백 많음"
    elif chars_per_10s >= 22 and len(texts) >= 4:
        score += 1.6
        reason = "밀도 높은 대화"
    else:
        reason = "일반 대화"

    # 3) 방송 메타/후원 안내/전파 잡담 감점
    meta_hits = sum(1 for w in _BORING_META_WORDS if w in full_text)
    if meta_hits >= 1:
        score -= min(3.2, 1.8 * meta_hits)
        reason = "방송진행/후원안내"

    # 4) 티키타카(질문+대답) · 감탄 · 리액션 키워드 가점
    q_cnt = full_text.count("?")
    ex_cnt = full_text.count("!")
    pw_cnt = sum(1 for tok in full_text.split() if captions.is_power_word(tok))
    if q_cnt >= 1 and len(texts) >= 3:
        score += 1.0
        reason = "티키타카/질답"
    if ex_cnt >= 1 or pw_cnt >= 2:
        score += min(1.8, 0.45 * pw_cnt + 0.3 * ex_cnt)
        if meta_hits == 0:
            reason = "리액션/에피소드"

    # 5) 장르 타겟 키워드 가점 (야방·유흥·텐션 / 여행·일상 / 토크·썰)
    gkws = GENRE_KEYWORDS.get(genre) or GENRE_KEYWORDS["nightlife"]
    g_hits = sum(1 for k in gkws if k in full_text)
    if g_hits >= 1 and meta_hits == 0:
        score += min(2.0, 0.75 * g_hits)
        if g_hits >= 2:
            reason = "타겟 핵심 에피소드"

    # 6) 웃음·채팅·후원 교차 시너지 가점
    r = cand.get("reasons") or {}
    if r.get("laugh", 0) >= 0.3:
        score += 1.4
        reason = "웃음 폭발"
    if r.get("chat", 0) >= 0.4 or r.get("donation", 0) >= 0.4:
        score += 1.2

    return round(max(0.5, min(10.0, score)), 2), reason


def judge_candidates(
    items: list[dict],
    segments: list[dict],
    corr: list[dict],
    max_llm_items: int = 10,
    timeout: float = 18.0,
    genre: str = "nightlife",
) -> bool:
    """후보 목록에 AI 재미 심사위원(규칙 + 선택적 로컬 Ollama LLM)을 적용해 점수와 제목을 다듬습니다.

    반환값: 로컬 Ollama LLM 이 실제로 1건 이상 심사했으면 True, 규칙 기반만 돌았으면 False.
    """
    if not items:
        return False

    # 1단계: 전체 후보에 0.01초 규칙 재미 필터 즉시 적용
    lines_cache: dict[int, list[dict]] = {}
    for it in items:
        lns = captions.lines_for(it, segments, corr) if segments else []
        lines_cache[id(it)] = lns
        fun_sc, _why = rule_fun_score(it, lns, genre=genre)
        if lns and it.get("kind") == "short":
            # 채점표(첫마디·맥락·감정·밀도·마무리)를 반반 섞고, 최소 점수에 못 미치면 순위를 더 내립니다
            rb = rubric.score(it, lns)["total"]
            fun_sc = 0.5 * fun_sc + 0.05 * rb - (1.0 if rb < rubric.MIN_SCORE else 0.0)
            fun_sc = max(0.5, min(10.0, fun_sc))
        it.setdefault("reasons", {})["fun"] = round(fun_sc / 10.0, 3)
        # 1점 → 0.37배(사실상 탈락), 5점 → 0.85배, 8점 → 1.21배, 10점 → 1.45배
        mult = 0.25 + 0.12 * fun_sc
        it["score"] = round(float(it["score"]) * mult, 4)

    # 2단계: 로컬 Ollama 가 켜져 있으면 상위 쇼츠 후보를 LLM 이 직접 읽어 0~10점 + 펀치라인 제목 보정
    info = detect_ollama(timeout=1.0)
    use_model = info.get("recommended")
    if not info["available"] or not use_model:
        return False

    top_shorts = sorted([x for x in items if x.get("kind") == "short"], key=lambda x: -x["score"])[:max_llm_items]
    used_llm = False
    for it in top_shorts:
        lns = lines_cache.get(id(it)) or []
        transcript = "\n".join(f"[{ln['start']:.1f}~{ln['end']:.1f}s] {ln['text']}" for ln in lns[:20])
        if len(re.sub(r"\s+", "", transcript)) < 15:
            continue
        prompt = (
            rubric.PROMPT
            + '반드시 JSON 으로만 답해라: {"hook":70,"coherence":80,"emotion":60,"value":50,"payoff":70,"title":"제목"}\n'
            f"대사:\n{transcript}"
        )
        body = {
            "model": use_model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
        }
        try:
            req = urllib.request.Request(
                f"{OLLAMA_HOST}/api/generate",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "unicut-llm"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.load(r)
            parsed = _extract_json(resp.get("response", ""))
            if not parsed or "hook" not in parsed:
                continue
            llm_sc = rubric.total(parsed) / 10.0
            used_llm = True
            it["reasons"]["fun"] = round(llm_sc / 10.0, 3)
            # LLM 점수를 추가 반영 (규칙보다 더 정밀한 문맥 평가)
            it["score"] = round(float(it["score"]) * (0.45 + 0.09 * llm_sc), 4)
            title = str(parsed.get("title") or "").strip()[:22]
            if len(title) >= 4:
                it["title"] = title
        except Exception as e:
            log.info("Ollama 재미 심사 건너뜀: %s", e)
            break
    return used_llm
