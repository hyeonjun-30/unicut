"""쇼츠 채점표 — 첫마디 · 맥락 · 감정 · 밀도 · 마무리 (0~100점).

항목과 비중은 공개 저장소 AgriciDaniel/claude-shorts (MIT License, © 2026 Daniel Agrici) 의
references/scoring-rubric.md 를 한국어 야방·토크 방송에 맞게 옮긴 것입니다.
  첫마디(hook) 0.30 · 혼자서도 이해됨(coherence) 0.25 · 감정(emotion) 0.20 · 밀도(value) 0.15 · 마무리(payoff) 0.10
규칙으로만 계산하므로 같은 영상이면 항상 같은 점수가 나옵니다. 로컬 LLM 이 있으면 같은 기준을 PROMPT 로 물어봅니다.
"""
from __future__ import annotations

import re

WEIGHTS = {"hook": 0.30, "coherence": 0.25, "emotion": 0.20, "value": 0.15, "payoff": 0.10}
MIN_SCORE = 60  # 원본 기준의 최소 점수 — 이보다 낮으면 순위를 내립니다

_HOOK = ("뭐야", "야!", "잠깐", "봐봐", "이거 봐", "큰일", "미쳤", "대박", "진짜", "왜", "내가", "솔직히", "사실", "깜짝", "헐")
_WEAK_OPEN = ("안녕하세요", "어서 오", "어서오", "반갑", "감사합니다", "자 그러면", "아무튼", "그래서", "근데 그거")
_NEEDS_CONTEXT = ("아까 말", "아까 얘기", "방금 말한", "그때 그", "말했듯이", "다시 돌아가")
_EMOTION = ("ㅋㅋ", "하하", "깜짝", "미쳤", "대박", "와 ", "와,", "아이씨", "죽겠", "무서", "좋아해", "고백", "사랑", "설레",
            "이쁘", "예쁘", "화나", "짜증", "망했", "헐", "어떡", "레전드", "큰일", "울")
_FILLER = {"어", "음", "그", "저", "아", "에", "뭐", "이제", "막"}
_ENDING = ("?", "!", "다", "요", "네", "냐", "지", "야", "까", "어", "해", "래", "죠", "자")

PROMPT = (
    "너는 한국 유튜브 쇼츠 편집 PD다. 아래 방송 대사를 다섯 항목으로 각각 0~100점 채점해라.\n"
    "- hook(첫마디): 첫 3초 말만 듣고도 넘기지 않을 만한가. 인사·잡담으로 시작하면 40점 이하\n"
    "- coherence(맥락): 앞 방송을 안 본 사람도 이해되나. 문장 중간에서 시작하거나 끊기면 10점 이하\n"
    "- emotion(감정): 웃음·놀람·설렘·분노 같은 감정이 실제로 드러나나\n"
    "- value(밀도): 군말·반복 없이 내용이 차 있나\n"
    "- payoff(마무리): 웃긴 한 방이나 결론으로 끝나나\n"
    "단순 후원 안내, 전파 잡담, 음성 인식 오류로 말이 안 되는 대사는 전부 30점 이하로 줘라.\n"
    "title 은 대사에 실제로 나온 상황만으로 20자 이내. 대사를 그대로 복사하지 말고, 없는 일을 지어내지 마라.\n"
)


def _clip(v: float) -> float:
    return max(0.0, min(100.0, v))


def total(parts: dict) -> float:
    return round(sum(_clip(float(parts.get(k, 0))) * w for k, w in WEIGHTS.items()), 1)


def score(cand: dict, lines: list[dict]) -> dict:
    """{hook, coherence, emotion, value, payoff, total}"""
    a, b = float(cand.get("start", 0)), float(cand.get("end", 0))
    dur = max(1.0, b - a)
    lns = [ln for ln in (lines or []) if (ln.get("text") or "").strip()]
    if not lns:
        return {**{k: 0.0 for k in WEIGHTS}, "total": 0.0}
    text = " ".join(ln["text"].strip() for ln in lns)
    first = " ".join(ln["text"].strip() for ln in lns if float(ln["start"]) - float(lns[0]["start"]) < 3.0)
    last = lns[-1]["text"].strip()
    lead = max(0.0, float(lns[0]["start"]) - a)      # 첫말까지의 정적
    tail = max(0.0, b - float(lns[-1]["end"]))       # 마지막 말 뒤의 정적

    hook = 45.0
    if any(k in first for k in _HOOK):
        hook += 20
    if "?" in first or "!" in first:
        hook += 15
    if re.search(r"\d", first):
        hook += 7
    if any(k in first for k in _WEAK_OPEN):
        hook -= 25
    hook -= min(45.0, lead * 9.0)

    coherence = 60.0
    if len(lns) >= 4:
        coherence += 15
    if "?" in text and len(lns) >= 3:
        coherence += 10
    if any(k in text for k in _NEEDS_CONTEXT):
        coherence -= 30
    if not last.rstrip(" .~").endswith(_ENDING):
        coherence -= 15

    emotion = 25.0 + min(55.0, 14.0 * sum(1 for k in _EMOTION if k in text)) + min(15.0, 5.0 * text.count("!"))
    r = cand.get("reasons") or {}
    emotion += 25.0 * float(r.get("laugh", 0) or 0)

    tokens = [re.sub(r"[^\w가-힣]", "", t) for t in text.split()]
    tokens = [t for t in tokens if t]
    filler = sum(1 for t in tokens if t in _FILLER) / max(1, len(tokens))
    spoken = sum(max(0.0, float(ln["end"]) - float(ln["start"])) for ln in lns) / dur
    uniq = len(set(tokens)) / max(1, len(tokens))
    value = 20.0 + 50.0 * min(1.0, spoken / 0.7) + 25.0 * uniq - 60.0 * max(0.0, filler - 0.15)

    payoff = 45.0
    if last.rstrip().endswith(("?", "!")):
        payoff += 20
    if last.rstrip(" .~").endswith(_ENDING):
        payoff += 15
    if any(k in last for k in _EMOTION):
        payoff += 15
    payoff -= min(35.0, max(0.0, tail - 1.0) * 8.0)

    parts = {"hook": hook, "coherence": coherence, "emotion": emotion, "value": value, "payoff": payoff}
    parts = {k: round(_clip(v), 1) for k, v in parts.items()}
    return {**parts, "total": total(parts)}
