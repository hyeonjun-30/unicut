"""하이라이트 찾기 — 네 가지 신호를 1초 단위로 만들고 합쳐서 봉우리를 고릅니다.

  소리   : 평소보다 확 커진 순간(RMS) + 급격한 음향 변화(Spectral Flux) + 목소리 톤 상승(Pitch 프록시).
           방송마다 기본 볼륨이 달라서 "그 방송의 앞뒤 5분" 과 비교합니다.
  말     : "미쳤다", "대박", "ㅋㅋ" 같은 리액션 말 + 사용자가 넣은 키워드 + 말이 갑자기 빨라지는 곳
  채팅   : 채팅이 몰린 곳. 소리 신호와 상호상관으로 그 방송의 반응 지연을 자동 추정하고(없으면 3~10초),
           시청자가 장면을 보고 몇 초 뒤에 치는 만큼 앞으로 당깁니다.
  후원   : 후원이 몰린 곳. 재미있는 장면을 보고 나서 후원하니까 그 앞 5~30초에 점수를 줍니다.
           금액이 크면 조금 더 (로그 비율).

정해진 규칙(코드)만으로 고릅니다. 결과가 매번 같고, 왜 골랐는지 신호별 점수로 보여줄 수 있습니다.
"""
from __future__ import annotations

import math
import re
import wave

import numpy as np

DEFAULT_KEYWORDS = [
    "미쳤", "대박", "레전드", "실화", "헐", "뭐야", "어떡해", "와", "진짜", "개웃",
    "ㅋㅋ", "하하하", "푸하하", "말도 안", "소름", "웃음", "박수", "축하",
    "죽었", "살았", "클러치", "나이스", "오마이갓", "잠깐만", "아니", "세상에",
    "큰일", "망했", "성공", "역전", "찢었", "미친", "어이없", "당황", "깜짝",
    "환장", "꿀잼", "존잼", "개꿀", "폭발", "터졌", "심장", "소리지", "눈물",
    "감동", "감사", "사랑해", "최고", "미안", "죄송",
    # 여행 · 일상 · 커플 · 베트남 현지 야방/브이로그 특화 키워드
    "얼마", "만원", "비싸", "싸다", "사기", "예쁘", "존예", "미인", "설레",
    "질투", "고백", "충격", "반전", "결국", "번호", "헌팅", "현지", "로컬",
    "맛집", "숙소", "호텔", "공항", "택시", "클럽", "야시장", "술",
]

WEIGHTS = {"audio": 1.0, "speech": 1.0, "chat": 1.2, "donation": 1.5}
DEFAULT_CHAT_LEAD = (3, 10)
LABELS = {
    "audio": "소리", "speech": "말", "chat": "채팅", "donation": "후원",
    "laugh": "웃음", "excite": "환호", "visual": "화면", "taste": "취향", "fun": "재미",
}


def speech_activity_per_second(wav_path: str, chunk_sec: int = 30) -> tuple[np.ndarray, list[dict]]:
    """faster-whisper 내장 Silero VAD (MIT)로 1초 단위 발화 비율과 발화 경계를 스트리밍 추출합니다.

    30초씩 읽어서 3시간 방송도 메모리를 거의 쓰지 않습니다.
    """
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        secs = int(math.ceil(n / sr))
        vad = np.zeros(max(1, secs), dtype=np.float32)
        spans: list[dict] = []
        if sr != 16000 or n < 1600:
            return vad, spans
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps
        except Exception:
            return vad, spans

        opts = VadOptions(min_silence_duration_ms=400, min_speech_duration_ms=200)
        chunk_frames = sr * chunk_sec
        offset_frames = 0
        while offset_frames < n:
            buf = w.readframes(chunk_frames)
            if not buf:
                break
            x = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0
            if len(x) >= 1600:
                try:
                    ts_list = get_speech_timestamps(x, opts, sampling_rate=sr)
                except TypeError:
                    ts_list = get_speech_timestamps(x, opts)
                for ts in ts_list:
                    a = (offset_frames + ts["start"]) / sr
                    b = (offset_frames + ts["end"]) / sr
                    if b <= a:
                        continue
                    spans.append({"start": round(a, 2), "end": round(b, 2)})
                    i0, i1 = int(a), min(secs - 1, int(b))
                    for i in range(max(0, i0), i1 + 1):
                        ov = min(b, i + 1.0) - max(a, float(i))
                        if ov > 0:
                            vad[i] = min(1.0, vad[i] + ov)
            offset_frames += len(x)
    return vad, spans


# ---------- 신호 만들기 ----------
def audio_features_per_second(wav_path: str) -> dict[str, np.ndarray]:
    """16kHz 모노 wav → 1초 단위 음향 흥분 특징 3종 (10초 청크 스트리밍).

      loud  : 1초마다 가장 큰 0.25초 구간의 dB (기존과 동일)
      flux  : 양의 스펙트럴 플럭스 (정적 소음·일정 BGM 보다 갑작스러운 변화에 강하게 반응)
      pitch : 85~450Hz 대역 자기상관 피크 기반 흥분도 프록시 (목소리 톤 급상승 포착)
    """
    with wave.open(wav_path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        hop = sr // 4
        win_fn = np.hanning(hop).astype(np.float32)
        min_lag = max(1, int(sr / 800))  # 여성·고음 웃음·비명(최대 800Hz)까지 포착
        max_lag = max(min_lag + 1, int(sr / 85))
        prev_spec: np.ndarray | None = None

        loud_vals: list[np.ndarray] = []
        flux_vals: list[np.ndarray] = []
        pitch_vals: list[np.ndarray] = []

        while True:
            buf = w.readframes(hop * 40)  # 10초씩 읽어서 메모리를 아낍니다 (3시간 방송도 괜찮게)
            if not buf:
                break
            x = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0
            k = len(x) // hop
            if k == 0:
                break
            frames = x[: k * hop].reshape(k, hop)

            # 1) RMS dB
            rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-10)
            loud_vals.append(20 * np.log10(rms))

            # 2) 반파 정류 스펙트럴 플럭스 (에너지 정규화해 단순 볼륨과 분리)
            spec = np.abs(np.fft.rfft(frames * win_fn, axis=1)).astype(np.float32)
            # 프레임마다 크기 변화를 잡되 절대 스케일이 너무 커지지 않게 log1p 적용
            lspec = np.log1p(spec)
            if prev_spec is None:
                diff = np.zeros_like(lspec)
                if k > 1:
                    diff[1:] = lspec[1:] - lspec[:-1]
            else:
                diff = np.empty_like(lspec)
                diff[0] = lspec[0] - prev_spec
                if k > 1:
                    diff[1:] = lspec[1:] - lspec[:-1]
            prev_spec = lspec[-1].copy()
            flux = np.sqrt(np.mean(np.maximum(0.0, diff) ** 2, axis=1))
            flux_vals.append(flux)

            # 3) FFT 기반 빠른 자기상관 피치 프록시 (무성음·저에너지 프레임은 0)
            p_arr = np.zeros(k, dtype=np.float32)
            n_fft = 1 << (hop * 2 - 1).bit_length()
            fx = np.fft.rfft(frames * win_fn, n=n_fft, axis=1)
            ac = np.fft.irfft(fx * np.conj(fx), n=n_fft, axis=1)[:, : min(n_fft // 2, max_lag + 1)]
            e0 = ac[:, 0]
            hi_lag = min(max_lag, ac.shape[1])
            for i in range(k):
                if rms[i] < 0.015 or e0[i] <= 1e-8 or hi_lag <= min_lag:
                    continue
                seg = ac[i, min_lag:hi_lag]
                max_val = float(np.max(seg))
                clarity = max_val / float(e0[i])
                if clarity >= 0.25 and max_val > 0:  # 주기성이 뚜렷한 유성음·고함만 채택
                    # 서브하모닉(옥타브 오류) 방지: 최댓값의 85% 이상인 첫 번째(가장 높은 주파수) 피크 선택
                    above = seg >= max_val * 0.85
                    idx = int(np.argmax(above))
                    # 평탄한 구간의 시작이 아니라 그 국소 피크로 이동
                    while idx + 1 < len(seg) and seg[idx + 1] > seg[idx]:
                        idx += 1
                    p_arr[i] = float(sr) / (min_lag + idx)
            pitch_vals.append(p_arr)

    secs = int(math.ceil(n / sr))
    loud_q = np.concatenate(loud_vals) if loud_vals else np.zeros(1, dtype=np.float32)
    flux_q = np.concatenate(flux_vals) if flux_vals else np.zeros(1, dtype=np.float32)
    pitch_q = np.concatenate(pitch_vals) if pitch_vals else np.zeros(1, dtype=np.float32)

    pad_len = max(0, secs * 4 - len(loud_q))
    loud_s = np.pad(loud_q, (0, pad_len), constant_values=-90)[: secs * 4].reshape(secs, 4).max(axis=1)
    flux_s = np.pad(flux_q, (0, max(0, secs * 4 - len(flux_q))), constant_values=0)[: secs * 4].reshape(secs, 4).max(axis=1)
    pitch_s = np.pad(pitch_q, (0, max(0, secs * 4 - len(pitch_q))), constant_values=0)[: secs * 4].reshape(secs, 4).max(axis=1)
    return {
        "loud": loud_s.astype(np.float32),
        "flux": flux_s.astype(np.float32),
        "pitch": pitch_s.astype(np.float32),
    }


def loudness_per_second(wav_path: str) -> np.ndarray:
    """16kHz 모노 wav → 1초마다 가장 큰 0.25초 구간의 dB (기존 호환용)."""
    return audio_features_per_second(wav_path)["loud"]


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


def audio_signal(db: np.ndarray, flux: np.ndarray | None = None, pitch: np.ndarray | None = None,
                 vad: np.ndarray | None = None) -> np.ndarray:
    z = np.clip(local_z(db), 0, 4) / 4
    burst = np.zeros_like(db)
    for lag in range(1, 5):  # 직전 4초보다 얼마나 튀었나
        burst = np.maximum(burst, db - np.roll(db, lag))
    burst[:4] = 0
    burst = np.clip(burst / 12, 0, 1)
    base = 0.7 * z + 0.3 * burst
    if flux is None and pitch is None:
        out = base
    else:
        parts = [(0.55, base)]
        if flux is not None and len(flux):
            m = min(len(db), len(flux))
            fz = np.zeros_like(db, dtype=np.float32)
            fz[:m] = np.clip(local_z(flux[:m]), 0, 4) / 4
            parts.append((0.25, fz))
        if pitch is not None and len(pitch):
            m = min(len(db), len(pitch))
            p_raw = pitch[:m].astype(np.float32)
            pz = np.zeros_like(db, dtype=np.float32)
            # 유성음이 있는 방송에서만 평소 톤 대비 상승폭을 계산
            if np.count_nonzero(p_raw > 0) >= 5:
                med_p = float(np.median(p_raw[p_raw > 0]))
                rise = np.where(p_raw > 0, (p_raw - med_p) / max(med_p, 80.0), 0.0)
                pz[:m] = np.clip(rise / 0.8, 0, 1)
            parts.append((0.20, pz))
        total_w = sum(w for w, _ in parts)
        out = sum(w * arr for w, arr in parts) / total_w

    # Silero VAD 가 실제 사람 말을 잡아낸 방송에서는, 말 없는 순수 잡음·BGM 구간을 부드럽게 억제
    if vad is not None and len(vad) and float(np.mean(vad > 0.1)) >= 0.03:
        m = min(len(out), len(vad))
        v = smooth(vad[:m].astype(np.float32), 5)
        gate = 0.72 + 0.28 * np.clip(v / 0.4, 0, 1)
        out = out.copy()
        out[:m] *= gate
    return out


def estimate_chat_lag(chat: list, ref_signal: np.ndarray, max_lag: int = 15, min_events: int = 15,
                      half_win: int = 3) -> tuple[int, int] | None:
    """소리 신호와 채팅 밀도의 상호상관(Cross-Correlation)으로 방송 고유 반응 지연을 추정합니다.

    arXiv:2407.12002 (MTAM) 아이디어를 의존성 없는 numpy 연산으로 단순화한 버전입니다.
    상관관계가 뚜렷하지 않으면 None 을 돌려보내 기본값(3~10초)을 쓰게 합니다.
    """
    n = len(ref_signal)
    if not chat or len(chat) < min_events or n < 30:
        return None
    raw = np.zeros(n, dtype=np.float32)
    for t, _amt in chat:
        i = int(t)
        if 0 <= i < n:
            raw[i] += 1.0
    if not np.any(raw > 0):
        return None
    c = smooth(raw, 5)
    r = smooth(ref_signal.astype(np.float32), 3)
    if float(np.std(c)) < 1e-6 or float(np.std(r)) < 1e-6:
        return None

    best_lag = None
    best_corr = -1.0
    for lag in range(0, min(max_lag, n // 4) + 1):
        a = r[: n - lag]
        b = c[lag:]
        sa, sb = float(np.std(a)), float(np.std(b))
        if sa < 1e-6 or sb < 1e-6:
            continue
        corr = float(np.dot(a - a.mean(), b - b.mean()) / (len(a) * sa * sb))
        if corr > best_corr:
            best_corr = corr
            best_lag = lag
    if best_lag is None or best_corr < 0.15:
        return None
    return max(0, best_lag - half_win), min(max_lag + 4, best_lag + half_win)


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
                  chat: list | None, donations: list | None, keywords: list[str],
                  audio_feat: dict[str, np.ndarray] | None = None,
                  chat_lead: tuple[int, int] | None = None) -> dict[str, np.ndarray]:
    n = int(math.ceil(duration))
    sig: dict[str, np.ndarray] = {}
    if audio_feat is not None and "loud" in audio_feat and len(audio_feat["loud"]):
        m = min(n, len(audio_feat["loud"]))
        a = np.zeros(n, dtype=np.float32)
        flux = audio_feat.get("flux")
        pitch = audio_feat.get("pitch")
        vad = audio_feat.get("vad")
        a[:m] = audio_signal(
            audio_feat["loud"][:m],
            flux[:m] if flux is not None else None,
            pitch[:m] if pitch is not None else None,
            vad[:m] if vad is not None else None,
        )
        sig["audio"] = normalize(smooth(a, 3))
    elif loud_db is not None and len(loud_db):
        a = np.zeros(n, dtype=np.float32)
        m = min(n, len(loud_db))
        a[:m] = audio_signal(loud_db[:m])
        sig["audio"] = normalize(smooth(a, 3))
    if segments:
        hits, rate = speech_signal(segments, n, keywords)
        rz = np.clip(local_z(smooth(rate, 5), 300), 0, 4) / 4
        sig["speech"] = normalize(smooth(hits, 7) + 0.3 * rz)
    if chat:
        lead = chat_lead
        if lead is None and "audio" in sig:
            lead = estimate_chat_lag(chat, sig["audio"])
        lead = lead or DEFAULT_CHAT_LEAD
        c = event_signal(chat, n, lead, use_amount=False)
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
    if len(keys) >= 2:
        # 교차 신호 시너지: 2개 이상 신호가 동시에 터진 구간(각 0.35 이상)에 최대 12% 가점
        active = sum((sig[k] >= 0.35).astype(np.float32) for k in keys)
        bonus = np.where(active >= 2, 1.0 + 0.06 * np.minimum(active - 1, 2), 1.0)
        x = np.clip(x * bonus, 0, 1.0)
    return smooth(x, 5)


# ---------- 구간 고르기 ----------
SHAPES = {
    # 봉우리 앞뒤로 몇 초, 최소·최대 길이, 봉우리 사이 최소 간격, 최대 몇 개
    # 쇼츠는 앞 여백을 11초로 줄여 지루한 도입부 없이 핵심 바로 앞에서 시작하게 합니다.
    "short": {"before": 11, "after": 15, "min": 15, "max": 59, "gap": 60, "count": 15, "pick": 5},
    "highlight": {"before": 30, "after": 25, "min": 30, "max": 90, "gap": 90, "count": 12, "pick": 8},
}


def snap(t: float, segments: list[dict], direction: str, limit: float = 6.0) -> float:
    """문장 중간에서 잘리지 않고, 맨 앞/뒤에 긴 빈 정적(멍 때림)도 남지 않게 발화 경계에 붙입니다."""
    if not segments:
        return t
    if direction == "start":
        # 1) t 가 문장 중간에 걸쳤으면 그 문장 시작(또는 너무 길면 다음 문장 시작)으로 스냅
        for idx, s in enumerate(segments):
            if s["start"] <= t <= s["end"]:
                if t - s["start"] <= limit:
                    return max(0.0, s["start"] - 0.25)
                if idx + 1 < len(segments) and segments[idx + 1]["start"] - t <= limit:
                    return max(0.0, segments[idx + 1]["start"] - 0.25)
                return t
        # 2) t 가 무음(문장 사이)이면, 바로 뒤 첫 문장이 1.2초 이상 떨어져 있을 때 앞 정적을 당겨 제거
        nxt = next((s for s in segments if s["start"] > t), None)
        if nxt is not None and 1.2 <= (nxt["start"] - t) <= max(limit, 8.0):
            return max(0.0, nxt["start"] - 0.35)
        return t

    if direction == "end":
        # 1) t 가 문장 중간에 걸쳤으면 그 문장 끝까지 자연스럽게 마무리
        for s in segments:
            if s["start"] <= t <= s["end"]:
                if s["end"] - t <= limit:
                    return s["end"] + 0.35
                return t
        # 2) t 가 무음이고 직전 문장 끝보다 1.8초 이상 늘어졌으면 뒷공백 정리
        prev = None
        for s in segments:
            if s["end"] <= t:
                prev = s
            else:
                break
        if prev is not None and 1.8 <= (t - prev["end"]) <= limit:
            return prev["end"] + 0.45
        return t

    return t


def _trim_leading_dead_air(a: float, b: float, snap_src: list[dict], duration: float,
                           min_dur: float, max_dur: float) -> tuple[float, float]:
    """클립 시작 직후 1.5초 넘게 아무 말 없는 빈 정적이 있으면 첫 발화 직전으로 시작점을 당깁니다."""
    if not snap_src:
        return a, b
    first = next((s for s in snap_src if s["end"] > a + 0.3 and s["start"] < b - 2.0), None)
    if first is None:
        return a, b
    lead_gap = first["start"] - a
    if lead_gap >= 1.5:
        new_a = max(0.0, first["start"] - 0.35)
        new_b = b
        if new_b - new_a < min_dur:
            new_b = min(duration, new_a + min_dur)
        if new_b - new_a > max_dur:
            new_b = new_a + max_dur
        if new_b - new_a >= min_dur * 0.85:
            return new_a, new_b
    return a, b


def text_between(segments: list[dict], a: float, b: float, limit: int = 220) -> str:
    t = " ".join(s["text"] for s in segments if s["end"] > a and s["start"] < b)
    return t if len(t) <= limit else t[:limit] + "…"


def _profile_vec(p: int, sig: dict[str, np.ndarray], n: int) -> np.ndarray:
    """봉우리 주변의 신호 프로필 벡터 (MMR 다양성 계산용)."""
    lo, hi = max(0, p - 8), min(n, p + 4)
    keys = sorted(sig.keys())
    v = np.array([float(sig[k][lo:hi].mean()) for k in keys], dtype=np.float32)
    norm = float(np.linalg.norm(v))
    return v / (norm + 1e-8) if norm > 1e-8 else v


def pick_candidates(score: np.ndarray, sig: dict[str, np.ndarray], duration: float,
                    segments: list[dict], kind: str, extra: float = 1.0,
                    shapes: dict | None = None, vad_spans: list[dict] | None = None,
                    diversity: bool = True) -> list[dict]:
    """extra > 1 이면 넉넉하게 (빠른 모드의 1차 고르기 — 말을 알아들은 뒤 다시 순위를 매기려고).

    diversity=True 이면 MMR(Maximal Marginal Relevance, Gygli et al. CVPR 2015)을 적용해
    1등은 그대로 두고, 2등부터는 비슷한 유형만 몰리지 않게 신호 조합이 다양한 명장면을 고릅니다.
    """
    sh = dict((shapes or SHAPES)[kind])
    n = len(score)
    if n < 20:
        return []
    count = int(round(sh["count"] * extra))
    order = np.argsort(-score)
    nz = score[score > 0]
    if not len(nz):
        return []
    floor = np.percentile(nz, 90 if extra <= 1 else 80)  # 위 10%(넉넉할 땐 20%) 안에서만 고릅니다

    # 1) 간격을 지키는 후보 풀 구성 (MMR 재정렬을 위해 최대 2배 넉넉히 수집)
    pool_limit = count * 2 if (diversity and extra <= 1 and len(sig) >= 2) else count
    pool: list[int] = []
    for i in order:
        if score[i] < floor or len(pool) >= pool_limit:
            break
        if i < 8 or i > n - 3:
            continue
        if all(abs(i - j) >= sh["gap"] for j in pool):
            pool.append(int(i))

    # 2) MMR 다양성 선택 (결정론적: 1등은 무조건 최고점, 이후 관련성 - 0.18 * 최대유사도)
    if diversity and extra <= 1 and len(sig) >= 2 and len(pool) > 1:
        vecs = {p: _profile_vec(p, sig, n) for p in pool}
        max_sc = float(max(score[p] for p in pool)) or 1.0
        chosen: list[int] = [pool[0]]
        remain = pool[1:]
        lam = 0.82
        while remain and len(chosen) < count:
            best_p, best_val = remain[0], -1e9
            for p in remain:
                rel = float(score[p]) / max_sc
                sim = max(float(np.dot(vecs[p], vecs[c])) for c in chosen)
                val = lam * rel - (1.0 - lam) * sim
                if val > best_val:
                    best_val, best_p = val, p
            chosen.append(best_p)
            remain.remove(best_p)
    else:
        chosen = pool[:count]

    snap_src = segments if segments else (vad_spans or [])
    out = []
    for rank, p in enumerate(chosen, 1):
        a = max(0.0, p - sh["before"])
        b = min(duration, p + sh["after"])
        if snap_src:
            a = max(0.0, snap(a, snap_src, "start"))
            b = min(duration, snap(b, snap_src, "end"))
            a, b = _trim_leading_dead_air(a, b, snap_src, duration, sh["min"], sh["max"])
        if b - a > sh["max"]:
            a = max(0.0, p - sh["max"] * 0.45)
            b = min(duration, a + sh["max"])
            if snap_src:
                a = max(0.0, snap(a, snap_src, "start"))
                b = min(duration, snap(b, snap_src, "end"))
        if b - a < sh["min"]:
            b = min(duration, a + sh["min"])
            a = max(0.0, b - sh["min"])
        lo, hi = max(0, p - 8), min(n, p + 4)
        reasons = {k: round(float(v[lo:hi].mean()), 3) for k, v in sig.items()}
        sc = float(score[p])
        # 채팅/후원이 없는 방송에서 발화 기록이 존재하는데도 구간 내 실제 말이 전무하면(거리 소음·오토바이 등) 감점
        if snap_src and "chat" not in sig and "donation" not in sig:
            spoken = sum(max(0.0, min(b, s["end"]) - max(a, s["start"])) for s in snap_src
                         if s["end"] > a and s["start"] < b)
            if spoken < 1.5:
                sc *= 0.45
        out.append({
            "kind": kind, "rank": rank, "peak": float(p), "start": round(a, 2), "end": round(b, 2),
            "score": round(sc, 4), "reasons": reasons,
            "text": text_between(segments or [], a, b),
            "picked": 1 if rank <= sh["pick"] else 0,
        })
    # 순수 소음 감점으로 순위가 바뀔 수 있으므로 extra<=1(최종 선택)일 때 점수순 재정렬
    if extra <= 1 and len(out) > 1 and snap_src and "chat" not in sig and "donation" not in sig:
        out.sort(key=lambda c: -c["score"])
        for idx, c in enumerate(out, 1):
            c["rank"] = idx
            c["picked"] = 1 if idx <= sh["pick"] else 0
    return out


def main_reason(reasons: dict) -> str:
    if not reasons:
        return ""
    k = max(reasons, key=reasons.get)
    return LABELS.get(k, k)
