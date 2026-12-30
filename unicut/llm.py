"""선택형 로컬 LLM (Ollama) 연동 — 기승전결 기반 제목 3개 추천 & 컷 경계 제안.

원칙
  - 100% 이 PC 안의 로컬 Ollama(http://127.0.0.1:11434)만 부릅니다. 영상·자막을 외부로 보내지 않습니다.
  - 추가 파이썬 패키지 없이 표준 라이브러리 urllib.request 만 사용합니다.
  - Ollama 가 없거나 꺼져 있어도 오류로 멈추지 않고, 규칙 기반 한국어 제목 3개를 안전하게 제안합니다.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from . import captions
from .aspects import log

OLLAMA_HOST = os.environ.get("UNICUT_OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = ("qwen2.5", "exaone", "gemma2", "gemma3", "llama3", "mistral")


def detect_ollama(timeout: float = 1.5) -> dict:
    """로컬 Ollama 실행 여부와 설치된 모델 목록을 확인합니다."""
    if os.environ.get("UNICUT_OFFLINE"):
        return {"available": False, "models": [], "recommended": None}
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags", headers={"User-Agent": "unicut-llm"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        models = [m.get("name", "") for m in (data.get("models") or []) if m.get("name")]
        rec = None
        for pref in PREFERRED_MODELS:
            for m in models:
                if pref in m.lower():
                    rec = m
                    break
            if rec:
                break
        if not rec and models:
            rec = models[0]
        return {"available": bool(models), "models": models, "recommended": rec}
    except Exception:
        return {"available": False, "models": [], "recommended": None}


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
    timeout: float = 20.0,
) -> dict:
    """로컬 Ollama 로 쇼츠 제목 3개 + 기승전결 추천 구간을 제안합니다 (없으면 규칙 폴백)."""
    info = detect_ollama(timeout=1.5)
    use_model = model or info.get("recommended")
    if not info["available"] or not use_model:
        return {
            "source": "rule",
            "model": None,
            "titles": _fallback_titles(cand, lines),
            "suggested_start": cand["start"],
            "suggested_end": cand["end"],
        }

    transcript = "\n".join(f"[{ln['start']:.1f}~{ln['end']:.1f}s] {ln['text']}" for ln in (lines or [])[:25])
    if not transcript.strip():
        transcript = (cand.get("text") or "").strip() or "(대사 없음)"

    prompt = (
        "너는 한국 유튜브 쇼츠(예능·브이로그·야방 스타일) 전문 편집자다.\n"
        f"현재 후보 구간: {cand['start']:.1f}초 ~ {cand['end']:.1f}초 (봉우리 {cand['peak']:.1f}초)\n"
        "아래 자막을 보고 반드시 JSON 으로만 답해라.\n"
        "- titles: 클릭하고 싶은 20자 이내 한국어 쇼츠 제목 3개 배열 (이모지 금지)\n"
        "- start: 이야기가 자연스럽게 시작하는 초 (숫자)\n"
        "- end: 리액션/결론이 깔끔히 닫히는 초 (숫자)\n"
        f"자막:\n{transcript}\n"
        '응답 형식: {"titles":["제목1","제목2","제목3"],"start":10.0,"end":35.0}'
    )
    payload = json.dumps({
        "model": use_model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.4},
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/generate",
            data=payload,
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
        # 원래 구간에서 너무 동떨어진 환각 시각은 안전하게 클램프
        if not (cand["start"] - 10 <= s < e <= cand["end"] + 10 and 5 <= e - s <= 59):
            s, e = float(cand["start"]), float(cand["end"])
        return {
            "source": "ollama",
            "model": use_model,
            "titles": titles,
            "suggested_start": round(s, 1),
            "suggested_end": round(e, 1),
        }
    except Exception as e:
        log.info("로컬 Ollama 호출 실패 (규칙 추천으로 폴백): %s", e)
        return {
            "source": "rule",
            "model": None,
            "titles": _fallback_titles(cand, lines),
            "suggested_start": cand["start"],
            "suggested_end": cand["end"],
        }
