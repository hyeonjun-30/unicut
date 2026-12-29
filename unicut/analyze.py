"""하이라이트 찾기 — 네 가지 신호를 1초 단위로 만들고 합쳐서 봉우리를 고릅니다.

  소리   : 평소보다 확 커진 순간 (웃음, 비명, 리액션). 방송마다 기본 볼륨이 달라서
           "그 방송의 앞뒤 5분" 과 비교합니다.
  말     : "미쳤다", "대박", "ㅋㅋ" 같은 리액션 말 + 사용자가 넣은 키워드 + 말이 갑자기 빨라지는 곳
  채팅   : 채팅이 몰린 곳. 시청자는 장면을 보고 몇 초 뒤에 치니까 6초 앞으로 당깁니다.
  후원   : 후원이 몰린 곳. 재미있는 장면을 보고 나서 후원하니까 그 앞 5~30초에 점수를 줍니다.
           금액이 크면 조금 더 (로그 비율).

정해진 규칙(코드)만으로 고릅니다. 결과가 매번 같고, 왜 골랐는지 신호별 점수로 보여줄 수 있습니다.
"""
from __future__ import annotations

import math
import re
import wave

import numpy as np

DEFAULT_KEYWORDS = ["미쳤", "대박", "레전드", "실화", "헐", "뭐야", "어떡해", "와", "진짜", "개웃",
                    "ㅋㅋ", "하하하", "푸하하", "말도 안", "소름", "웃음", "박수", "축하"]

WEIGHTS = {"audio": 1.0, "speech": 1.0, "chat": 1.2, "donation": 1.5}
LABELS = {"audio": "소리", "speech": "말", "chat": "채팅", "donation": "후원"}


# ---------- 신호 만들기 ----------
def loudness_per_second(wav_path: str) -> np.ndarray:
    """16kHz 모노 wav → 1초마다 가장 큰 0.25초 구간의 dB."""
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        hop = sr // 4
        vals = []
        while True:
            buf = w.readframes(hop * 40)  # 10초씩 읽어서 메모리를 아낍니다 (3시간 방송도 괜찮게)
            if not buf:
                break
            x = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0
            k = len(x) // hop
            if k == 0:
                break
            x = x[: k * hop].reshape(k, hop)
            rms = np.sqrt(np.mean(x * x, axis=1) + 1e-10)
            vals.append(20 * np.log10(rms))
    q = np.concatenate(vals) if vals else np.zeros(1)
    secs = int(math.ceil(n / sr))
    q = np.pad(q, (0, max(0, secs * 4 - len(q))), constant_values=-90)[: secs * 4]
    return q.reshape(secs, 4).max(axis=1)


def rolling(x: np.ndarray, win: int, fn) -> np.ndarray:
    out = np.empty_like(x, dtype=np.float32)
    h = win // 2
    # 3시간 = 10800초. 30초 간격으로 기준을 계산하고 사이는 이어 붙입니다 (빠르게)
    step = 30
    idx = np.arange(0, len(x), step)
    base = np.array([fn(x[max(0, i - h): i + h + 1]) for i in idx], dtype=np.float32)
    out[:] = np.interp(np.arange(len(x)), idx, base)
    return out


def local_z(x: np.ndarray, win: int = 300) -> np.ndarray:
    med = rolling(x, win, np.median)
    mad = rolling(np.abs(x - med), win, np.median) * 1.4826 + 1e-3
    return (x - med) / mad


def audio_signal(db: np.ndarray) -> np.ndarray:
    z = np.clip(local_z(db), 0, 4) / 4
    burst = np.zeros_like(db)
    for lag in range(1, 5):  # 직전 4초보다 얼마나 튀었나
        burst = np.maximum(burst, db - np.roll(db, lag))
    burst[:4] = 0
    burst = np.clip(burst / 12, 0, 1)
    return 0.7 * z + 0.3 * burst


def matches(keyword: str, word: str) -> bool:
    """한 글자 키워드("와", "헐")는 그 말 하나만 했을 때만 — "와서" 같은 말에 걸리지 않게."""
    k = keyword.strip()
    if not k:
        return False
    if len(k) == 1:
        return word.strip(" !?.,~…") == k
    return k in word


def speech_signal(segments: list[dict], n: int, keywords: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """(리액션 말 점수, 말 빠르기 점수)"""
    hits = np.zeros(n, dtype=np.float32)
    rate = np.zeros(n, dtype=np.float32)
    kws = [k.strip() for k in keywords if k.strip()]
    for seg in segments:
        words = seg.get("words") or [{"start": seg["start"], "end": seg["end"], "word": seg["text"]}]
        for w in words:
            t = int(w["start"])
            if not 0 <= t < n:
                continue
            txt = w["word"]
            rate[t] += len(re.sub(r"\s", "", txt))
            if any(matches(k, txt) for k in kws):
                hits[t] += 1
        # 문장 단위로도 한 번 더 (단어가 쪼개져서 키워드를 놓치는 경우)
        t0 = int(seg["start"])
        if 0 <= t0 < n and any(len(k.strip()) > 1 and k.strip() in seg["text"] for k in kws):
            hits[t0] += 0.5
    return hits, rate


def event_signal(events: list[tuple[float, float]], n: int, lead: tuple[int, int], use_amount: bool) -> np.ndarray:
    """채팅·후원 → 그 일이 일어나기 '앞' 구간에 점수. lead=(앞으로 몇 초부터, 몇 초까지)."""
    raw = np.zeros(n, dtype=np.float32)
    for t, amount in events:
        i = int(t)
        if 0 <= i < n:
            raw[i] += (1 + math.log10(1 + amount / 1000)) if use_amount and amount > 0 else 1
    a, b = lead
    out = np.zeros(n, dtype=np.float32)
    for back in range(a, b + 1):
        out[: n - back] += raw[back:]
    return out / max(1, b - a + 1)


def normalize(x: np.ndarray) -> np.ndarray:
    if not np.any(x > 0):
        return np.zeros_like(x)
    hi = np.percentile(x[x > 0], 99) if np.count_nonzero(x) > 20 else x.max()
    return np.clip(x / (hi + 1e-6), 0, 1)


def smooth(x: np.ndarray, k: int = 5) -> np.ndarray:
    if len(x) < k:
        return x
    return np.convolve(x, np.ones(k) / k, mode="same")


def build_signals(duration: float, loud_db: np.ndarray | None, segments: list[dict] | None,
                  chat: list | None, donations: list | None, keywords: list[str]) -> dict[str, np.ndarray]:
    n = int(math.ceil(duration))
    sig: dict[str, np.ndarray] = {}
    if loud_db is not None and len(loud_db):
        a = np.zeros(n, dtype=np.float32)
        m = min(n, len(loud_db))
        a[:m] = audio_signal(loud_db[:m])
        sig["audio"] = normalize(smooth(a, 3))
    if segments:
        hits, rate = speech_signal(segments, n, keywords)
        rz = np.clip(local_z(smooth(rate, 5), 300), 0, 4) / 4
        sig["speech"] = normalize(smooth(hits, 7) + 0.3 * rz)
    if chat:
        c = event_signal(chat, n, (3, 10), use_amount=False)
        c = smooth(c, 10)
        sig["chat"] = normalize(np.clip(local_z(c, 600), 0, 6))
    if donations:
        sig["donation"] = normalize(smooth(event_signal(donations, n, (5, 30), use_amount=True), 5))
    return sig


def combine(sig: dict[str, np.ndarray], weights: dict[str, float] | None = None) -> np.ndarray:
    weights = weights or WEIGHTS
    keys = [k for k in sig if weights.get(k, 0) > 0]
    if not keys:
        return np.zeros(1)
    total = sum(weights[k] for k in keys)
    x = sum(sig[k] * weights[k] for k in keys) / total
    return smooth(x, 5)


# ---------- 구간 고르기 ----------
SHAPES = {
    # 봉우리 앞뒤로 몇 초, 최소·최대 길이, 봉우리 사이 최소 간격, 최대 몇 개
    "short": {"before": 22, "after": 13, "min": 15, "max": 59, "gap": 60, "count": 15, "pick": 5},
    "highlight": {"before": 35, "after": 25, "min": 30, "max": 90, "gap": 90, "count": 12, "pick": 8},
}


def snap(t: float, segments: list[dict], direction: str, limit: float = 4.0) -> float:
    """문장 중간에서 잘리지 않게, 가까운 문장 시작(앞쪽)·끝(뒤쪽)에 붙입니다."""
    best = t
    for s in segments:
        if direction == "start" and s["start"] <= t <= s["end"] and t - s["start"] <= limit:
            best = s["start"] - 0.2
        if direction == "end" and s["start"] <= t <= s["end"] and s["end"] - t <= limit:
            best = s["end"] + 0.3
    return best


def text_between(segments: list[dict], a: float, b: float, limit: int = 220) -> str:
    t = " ".join(s["text"] for s in segments if s["end"] > a and s["start"] < b)
    return t if len(t) <= limit else t[:limit] + "…"


def pick_candidates(score: np.ndarray, sig: dict[str, np.ndarray], duration: float,
                    segments: list[dict], kind: str, extra: float = 1.0) -> list[dict]:
    """extra > 1 이면 넉넉하게 (빠른 모드의 1차 고르기 — 말을 알아들은 뒤 다시 순위를 매기려고)."""
    sh = SHAPES[kind]
    n = len(score)
    if n < 20:
        return []
    count = int(round(sh["count"] * extra))
    order = np.argsort(-score)
    nz = score[score > 0]
    if not len(nz):
        return []
    floor = np.percentile(nz, 90 if extra <= 1 else 80)  # 위 10%(넉넉할 땐 20%) 안에서만 고릅니다
    chosen: list[int] = []
    for i in order:
        if score[i] < floor or len(chosen) >= count:
            break
        if i < 8 or i > n - 3:
            continue
        if all(abs(i - j) >= sh["gap"] for j in chosen):
            chosen.append(int(i))

    out = []
    for rank, p in enumerate(chosen, 1):
        a = max(0.0, p - sh["before"])
        b = min(duration, p + sh["after"])
        if segments:
            a, b = max(0.0, snap(a, segments, "start")), min(duration, snap(b, segments, "end"))
        if b - a > sh["max"]:
            a = max(0.0, p - sh["max"] * 0.6)
            b = min(duration, a + sh["max"])
        if b - a < sh["min"]:
            b = min(duration, a + sh["min"])
            a = max(0.0, b - sh["min"])
        lo, hi = max(0, p - 8), min(n, p + 4)
        reasons = {k: round(float(v[lo:hi].mean()), 3) for k, v in sig.items()}
        out.append({
            "kind": kind, "rank": rank, "peak": float(p), "start": round(a, 2), "end": round(b, 2),
            "score": round(float(score[p]), 4), "reasons": reasons,
            "text": text_between(segments or [], a, b),
            "picked": 1 if rank <= sh["pick"] else 0,
        })
    return out


def main_reason(reasons: dict) -> str:
    if not reasons:
        return ""
    k = max(reasons, key=reasons.get)
    return LABELS.get(k, k)
