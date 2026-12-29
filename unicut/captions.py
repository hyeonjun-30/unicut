"""자막 줄 만들기 · 교정 사전 · SRT.

자막은 한 군데(lines_for)에서만 만듭니다. 화면 미리보기, 영상에 넣는 자막, SRT 가 모두 같은 줄을 씁니다.
  1) 사람이 고친 자막이 있으면 그것
  2) 없으면 음성 인식 결과를 화면에 맞는 길이로 묶고, 교정 사전을 적용
시각은 전부 '원본 영상 기준 초' 입니다. 영상에 넣을 때만 구간 시작을 0 으로 바꿉니다.
"""
from __future__ import annotations

from pathlib import Path

MAX_CHARS = {"short": 13, "highlight": 24}  # 세로 화면은 한 줄에 13자 정도가 읽기 좋습니다


def apply_corrections(text: str, corr: list[dict]) -> str:
    for c in corr:  # 긴 말부터 (db.corrections 가 길이순으로 줍니다) — "우니쿤님" 이 "우니쿤" 보다 먼저
        w, r = c["wrong"], c["right"]
        if not w or w not in text:
            continue
        # 이미 맞게 쓴 말은 건드리지 않게 잠깐 숨겨둡니다 ("니쿤→우니쿤" 이 "우우니쿤" 을 만들지 않게)
        text = text.replace(r, "\0").replace(w, r).replace("\0", r)
    return text


def chunks(segments: list[dict], a: float, b: float, max_chars: int, max_gap: float = 0.8) -> list[dict]:
    """구간 안의 단어를 화면에 보여줄 덩어리로 묶습니다."""
    words = []
    for s in segments:
        if s["end"] < a or s["start"] > b:
            continue
        ws = s.get("words") or [{"start": s["start"], "end": s["end"], "word": s["text"]}]
        words += [w for w in ws if w["end"] > a and w["start"] < b]

    raw, cur, cs, ce = [], "", None, None
    for w in words:
        txt = w["word"].strip()
        if not txt:
            continue
        gap = (w["start"] - ce) if ce is not None else 0
        if cur and (len(cur) + 1 + len(txt) > max_chars or gap > max_gap):
            raw.append((cs, ce, cur))
            cur, cs = "", None
        cur = (cur + " " + txt).strip()
        cs = w["start"] if cs is None else cs
        ce = w["end"]
    if cur:
        raw.append((cs, ce, cur))

    out = []
    for i, (s, e, t) in enumerate(raw):
        # 다음 자막이 나올 때까지 조금 더 남겨두되 겹치지 않게, 너무 짧으면 0.8초는 보이게
        nxt = raw[i + 1][0] if i + 1 < len(raw) else e + 1.2
        e2 = min(max(e + 0.25, s + 0.8), nxt, b)
        out.append({"start": round(max(a, s), 2), "end": round(e2, 2), "text": t})
    return out


def lines_for(cand: dict, segments: list[dict], corr: list[dict]) -> list[dict]:
    a, b = float(cand["start"]), float(cand["end"])
    if cand.get("captions") is not None:
        # 사람이 고친 자막. 나중에 구간을 줄였으면 구간 밖 줄은 빠집니다
        lines = [ln for ln in clean_lines(cand["captions"], a, b) if ln["text"].strip()]
        for ln in lines:  # 사전에 나중에 넣은 말도 고친 자막에 적용 (이미 맞게 고친 말은 그대로)
            ln["text"] = apply_corrections(ln["text"], corr)
        return lines
    lines = chunks(segments, a, b, MAX_CHARS.get(cand["kind"], 18))
    for ln in lines:
        ln["text"] = apply_corrections(ln["text"], corr)
    return lines


def clean_lines(lines: list, a: float, b: float) -> list[dict]:
    """화면에서 보낸 자막 줄 검사 — 구간 밖, 거꾸로 된 시각, 너무 긴 글은 고칩니다."""
    out = []
    for ln in lines or []:
        try:
            s, e = float(ln["start"]), float(ln["end"])
        except (KeyError, TypeError, ValueError):
            continue
        t = str(ln.get("text", "")).replace("\n", " ").strip()[:80]
        s, e = max(a, s), min(b, e)
        if e - s >= 0.2:
            out.append({"start": round(s, 2), "end": round(e, 2), "text": t})
    return sorted(out, key=lambda x: x["start"])


def relative(lines: list[dict], a: float) -> list[tuple[float, float, str]]:
    return [(ln["start"] - a, ln["end"] - a, ln["text"]) for ln in lines if ln["text"].strip()]


def srt_time(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(path: Path, rel_lines: list[tuple[float, float, str]]) -> None:
    body = []
    for i, (s, e, t) in enumerate([x for x in rel_lines if x[1] > x[0]], 1):
        body.append(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n")
    path.write_text("\n".join(body), encoding="utf-8-sig")  # 메모장·유튜브 모두 한글이 안 깨지게 BOM
