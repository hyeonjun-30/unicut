"""자막 줄 만들기 · 단어 타임스탬프 · 예능 키워드 강조 · 자동 제목 · 교정 사전 · SRT.

자막은 한 군데(lines_for)에서만 만듭니다. 화면 미리보기, 영상에 넣는 자막, SRT 가 모두 같은 줄을 씁니다.
  1) 사람이 고친 자막이 있으면 그것
  2) 없으면 음성 인식 결과를 화면에 맞는 길이로 묶고(단어별 시각 보존), 교정 사전을 적용
시각은 전부 '원본 영상 기준 초' 입니다. 영상에 넣을 때만 구간 시작을 0 으로 바꿉니다.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

MAX_CHARS = {"short": 13, "highlight": 24}  # 세로 화면은 한 줄에 13자 정도가 읽기 좋습니다

POWER_WORDS = (
    "미쳤", "대박", "레전드", "실화", "헐", "뭐야", "어떡해", "진짜", "개웃", "ㅋㅋ",
    "하하", "소름", "죽었", "살았", "나이스", "오마이갓", "잠깐만", "세상에", "큰일",
    "망했", "성공", "역전", "찢었", "미친", "어이없", "당황", "깜짝", "꿀잼", "존잼",
    "폭발", "터졌", "최고", "사랑해", "충격", "반전", "결국",
    "얼마", "만원", "비싸", "싸다", "사기", "예쁘", "존예", "미인", "설레",
    "질투", "고백", "눈물", "번호", "헌팅", "현지", "로컬", "맛집",
)


def apply_corrections(text: str, corr: list[dict]) -> str:
    for c in corr:  # 긴 말부터 (db.corrections 가 길이순으로 줍니다) — "우니쿤님" 이 "우니쿤" 보다 먼저
        w, r = c["wrong"], c["right"]
        if not w or w not in text:
            continue
        # 이미 맞게 쓴 말은 건드리지 않게 잠깐 숨겨둡니다 ("니쿤→우니쿤" 이 "우우니쿤" 을 만들지 않게)
        text = text.replace(r, "\0").replace(w, r).replace("\0", r)
    return text


def is_power_word(word: str) -> bool:
    """예능/팝 자막에서 포인트 색으로 강조할 핵심 단어(숫자·금액·감탄·리액션)인지 판별합니다."""
    w = (word or "").strip()
    if not w:
        return False
    if re.search(r"\d", w) or "!" in w or "?" in w:
        return True
    return any(k in w for k in POWER_WORDS)


def synthesize_words(start: float, end: float, text: str) -> list[dict]:
    """단어별 시각이 없는 자막(사람이 직접 고친 자막 등)은 글자 수 비율로 단어 시각을 배분합니다."""
    tokens = [t for t in (text or "").split() if t]
    if not tokens:
        return []
    dur = max(0.1, end - start)
    weights = [max(1, len(t)) for t in tokens]
    total = sum(weights)
    cur = start
    out = []
    for tok, wt in zip(tokens, weights):
        step = dur * wt / total
        out.append({"start": round(cur, 2), "end": round(cur + step, 2), "word": tok})
        cur += step
    return out


def _plain(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣ぁ-んァ-ヶ一-龥]", "", (s or "").lower())


def align_words(line: dict, segments: list[dict], pad: float = 0.2) -> list[dict]:
    """사람이 고친 자막 글을 음성 인식 단어와 맞대어, 단어마다 '실제로 말한 시각' 을 되찾습니다.

    글자 수로 나눠 갖기(synthesize_words)만 하면 강조 글자가 말과 따로 놉니다.
    절반도 안 맞으면(완전히 새로 쓴 글) 빈 목록을 돌려줍니다.
    """
    a, b = float(line["start"]), float(line["end"])
    heard: list[tuple[str, float, float]] = []   # 글자마다 (글자, 시작, 끝)
    for seg in segments or []:
        if seg["end"] < a - 1 or seg["start"] > b + 1:
            continue
        for w in seg.get("words") or []:
            ws, we = float(w["start"]), float(w["end"])
            if not (a - pad <= (ws + we) / 2 <= b + pad):
                continue
            t = _plain(w["word"])
            for i, ch in enumerate(t):
                step = (we - ws) / len(t)
                heard.append((ch, ws + step * i, ws + step * (i + 1)))
    tokens = [t for t in (line.get("text") or "").split() if t]
    flat = "".join(_plain(t) for t in tokens)
    if not heard or not flat:
        return []
    at: dict[int, int] = {}
    for i, j, n in SequenceMatcher(None, flat, "".join(h[0] for h in heard), autojunk=False).get_matching_blocks():
        for k in range(n):
            at[i + k] = j + k
    if len(at) < len(flat) * 0.5:
        return []

    out, pos = [], 0
    for tok in tokens:
        n = len(_plain(tok))
        hit = [at[k] for k in range(pos, pos + n) if k in at]
        pos += n
        out.append({"word": tok, "start": heard[hit[0]][1] if hit else None, "end": heard[hit[-1]][2] if hit else None})
    # 인식에 없던 단어는 양옆 단어 사이를 글자 수로 나눕니다
    i = 0
    while i < len(out):
        if out[i]["start"] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j]["start"] is None:
            j += 1
        lo = out[i - 1]["end"] if i else a
        hi = out[j]["start"] if j < len(out) else max(b, lo + 0.2 * (j - i))
        for w, f in zip(out[i:j], synthesize_words(lo, max(hi, lo + 0.05 * (j - i)), " ".join(x["word"] for x in out[i:j]))):
            w["start"], w["end"] = f["start"], f["end"]
        i = j
    prev = a
    for w in out:
        w["start"] = round(min(b, max(prev, float(w["start"]))), 2)
        w["end"] = round(min(b, max(w["start"] + 0.05, float(w["end"]))), 2)
        prev = w["start"]
    return out


def chunks(segments: list[dict], a: float, b: float, max_chars: int, max_gap: float = 0.8) -> list[dict]:
    """구간 안의 단어를 화면에 보여줄 덩어리로 묶습니다 (단어별 시각도 함께 보존)."""
    words = []
    for s in segments:
        if s["end"] < a or s["start"] > b:
            continue
        ws = s.get("words") or [{"start": s["start"], "end": s["end"], "word": s["text"]}]
        words += [w for w in ws if w["end"] > a and w["start"] < b]

    raw, cur, cur_ws, cs, ce = [], "", [], None, None
    for w in words:
        txt = w["word"].strip()
        if not txt:
            continue
        gap = (w["start"] - ce) if ce is not None else 0
        if cur and (len(cur) + 1 + len(txt) > max_chars or gap > max_gap):
            raw.append((cs, ce, cur, cur_ws))
            cur, cur_ws, cs = "", [], None
        cur = (cur + " " + txt).strip()
        ws_s = max(a, float(w["start"]))
        ws_e = min(b, max(ws_s + 0.08, float(w["end"])))
        cur_ws.append({"start": round(ws_s, 2), "end": round(ws_e, 2), "word": txt})
        cs = w["start"] if cs is None else cs
        ce = w["end"]
    if cur:
        raw.append((cs, ce, cur, cur_ws))

    out = []
    for i, (s, e, t, ws) in enumerate(raw):
        # 다음 자막이 나올 때까지 조금 더 남겨두되 겹치지 않게, 너무 짧으면 0.8초는 보이게
        nxt = raw[i + 1][0] if i + 1 < len(raw) else e + 1.2
        e2 = min(max(e + 0.25, s + 0.8), nxt, b)
        out.append({"start": round(max(a, s), 2), "end": round(e2, 2), "text": t, "words": ws})
    return out


def _apply_corr_line(ln: dict, corr: list[dict]) -> dict:
    old_text = ln["text"]
    new_text = apply_corrections(old_text, corr)
    ln["text"] = new_text
    if ln.get("words"):
        if new_text != old_text:
            # 공백 포함 구문 교정("이 더운 나라의" → "이 더운 나라에")이 단어 목록에도 빠짐없이 반영되도록 동기화
            orig_ws = ln["words"]
            new_tokens = new_text.split()
            if len(new_tokens) == len(orig_ws):
                for w, tok in zip(orig_ws, new_tokens):
                    w["word"] = tok
            else:
                ln["words"] = synthesize_words(float(ln["start"]), float(ln["end"]), new_text)
        else:
            for w in ln["words"]:
                w["word"] = apply_corrections(w["word"], corr)
    return ln


def lines_for(cand: dict, segments: list[dict], corr: list[dict]) -> list[dict]:
    a, b = float(cand["start"]), float(cand["end"])
    if cand.get("captions") is not None:
        # 사람이 고친 자막. 나중에 구간을 줄였으면 구간 밖 줄은 빠집니다
        lines = [ln for ln in clean_lines(cand["captions"], a, b) if ln["text"].strip()]
        for ln in lines:  # 사전에 나중에 넣은 말도 고친 자막에 적용 (이미 맞게 고친 말은 그대로)
            _apply_corr_line(ln, corr)
            ws = align_words(ln, segments)
            if ws:
                ln["words"] = ws
        return lines
    lines = chunks(segments, a, b, MAX_CHARS.get(cand["kind"], 18))
    for ln in lines:
        _apply_corr_line(ln, corr)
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


def _trim_title_words(text: str, max_len: int) -> str:
    """단어 중간에서 뚝 끊기지 않도록 어절 단위로 제목 길이를 맞춥니다."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if len(t) <= max_len:
        return t
    # 문장 부호로 먼저 자를 수 있으면 자연스러운 완결 절을 선택
    for sep in ("!", "?", ".", ","):
        idx = t.find(sep)
        if 4 <= idx < max_len:
            return t[: idx + 1].strip()
    words = t.split()
    acc = ""
    for w in words:
        cand = (acc + " " + w).strip() if acc else w
        if len(cand) > max_len - 1:
            break
        acc = cand
    if len(acc) >= 4:
        return acc.rstrip(" ,.") + "…"
    return t[: max_len - 1].rstrip() + "…"


def auto_title(cand: dict, lines: list[dict], max_len: int = 22) -> str:
    """쇼츠 상단 제목 띠용 짧은 후킹 제목을 자동 추천합니다 (윈도우 폰트 깨짐 방지를 위해 이모지 미사용)."""
    existing = (cand.get("title") or "").strip()
    if existing:
        return _trim_title_words(existing, max_len)
    peak = float(cand.get("peak", 0))
    best_text, best_sc = "", -1.0
    for ln in lines or []:
        txt = re.sub(r"\s+", " ", (ln.get("text") or "").strip())
        if len(txt) < 4:
            continue
        mid = (float(ln["start"]) + float(ln["end"])) * 0.5
        sc = 1.0 / (1.0 + abs(mid - peak) * 0.15)
        if any(is_power_word(tok) for tok in txt.split()):
            sc += 1.2
        # 한 줄에 깔끔히 들어오는 완결된 짧은 문장을 강하게 우대
        if 5 <= len(txt) <= max_len:
            sc += 0.9
        if txt.endswith(("!", "?", "요", "다", "야", "지", "네", "죠")):
            sc += 0.35
        if sc > best_sc:
            best_sc, best_text = sc, txt
    if best_text:
        return _trim_title_words(best_text, max_len)

    reasons = cand.get("reasons") or {}
    if reasons.get("laugh", 0) >= 0.35:
        return "웃음 폭발 레전드 순간"
    if reasons.get("donation", 0) >= 0.4:
        return "후원 터진 하이라이트"
    if reasons.get("chat", 0) >= 0.4:
        return "채팅창 난리 난 장면"
    if reasons.get("excite", 0) >= 0.35:
        return "현장 텐션 폭발 순간"
    return "놓치면 아쉬운 명장면"


def relative(lines: list[dict], a: float) -> list[tuple[float, float, str]]:
    """SRT 및 단순 자막용 (시작초, 끝초, 글자) 튜플 리스트."""
    return [(ln["start"] - a, ln["end"] - a, ln["text"]) for ln in lines if ln["text"].strip()]


def relative_rich(lines: list[dict], a: float) -> list[dict]:
    """단어별 시각까지 구간 시작 0 기준으로 맞춘 자막 리스트 (예능·팝 ASS 렌더링용)."""
    out = []
    for ln in lines:
        txt = (ln.get("text") or "").strip()
        if not txt:
            continue
        s = max(0.0, float(ln["start"]) - a)
        e = max(s + 0.1, float(ln["end"]) - a)
        raw_ws = ln.get("words") or synthesize_words(float(ln["start"]), float(ln["end"]), txt)
        ws = []
        for w in raw_ws:
            wt = (w.get("word") or "").strip()
            if not wt:
                continue
            ws_s = max(s, float(w["start"]) - a)
            ws_e = min(e, max(ws_s + 0.05, float(w["end"]) - a))
            ws.append({"start": round(ws_s, 2), "end": round(ws_e, 2), "word": wt})
        if not ws:
            ws = synthesize_words(s, e, txt)
        out.append({"start": round(s, 2), "end": round(e, 2), "text": txt, "words": ws})
    return out


def shift_rich(lines: list[dict], offset: float) -> list[dict]:
    """맨 앞 훅(예: 1.5초)을 붙였을 때 본편 자막·단어 시각을 offset 만큼 뒤로 밉니다."""
    if offset <= 0:
        return lines
    out = []
    for ln in lines:
        ws = [
            {"start": round(w["start"] + offset, 2), "end": round(w["end"] + offset, 2), "word": w["word"]}
            for w in (ln.get("words") or [])
        ]
        out.append({
            "start": round(ln["start"] + offset, 2),
            "end": round(ln["end"] + offset, 2),
            "text": ln["text"],
            "words": ws,
        })
    return out


def _map_time(t: float, keeps: list[tuple[float, float]]) -> float:
    acc = 0.0
    for ks, ke in keeps:
        if t <= ks:
            return acc
        if t <= ke:
            return acc + (t - ks)
        acc += ke - ks
    return acc


def remap_rich(lines: list[dict], keeps: list[tuple[float, float]]) -> list[dict]:
    """무음 점프컷으로 유지 구간(keeps)만 남았을 때 자막·단어 시각을 새 타임라인에 맞춥니다."""
    if not keeps:
        return lines
    out = []
    for ln in lines:
        s = _map_time(float(ln["start"]), keeps)
        e = _map_time(float(ln["end"]), keeps)
        if e - s < 0.15:
            continue
        ws = []
        for w in (ln.get("words") or []):
            ws_s = _map_time(float(w["start"]), keeps)
            ws_e = max(ws_s + 0.05, _map_time(float(w["end"]), keeps))
            ws.append({"start": round(ws_s, 2), "end": round(min(e, ws_e), 2), "word": w["word"]})
        out.append({"start": round(s, 2), "end": round(e, 2), "text": ln["text"], "words": ws})
    return out


def rich_to_tuples(lines: list[dict]) -> list[tuple[float, float, str]]:
    return [(ln["start"], ln["end"], ln["text"]) for ln in lines if ln["end"] > ln["start"] and ln["text"].strip()]


def srt_time(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(path: Path, rel_lines: list[tuple[float, float, str]]) -> None:
    body = []
    for i, (s, e, t) in enumerate([x for x in rel_lines if x[1] > x[0]], 1):
        body.append(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n")
    path.write_text("\n".join(body), encoding="utf-8-sig")  # 메모장·유튜브 모두 한글이 안 깨지게 BOM
