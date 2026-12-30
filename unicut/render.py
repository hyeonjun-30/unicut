"""영상 만들기 — 세로 쇼츠(예능/팝/브이로그 자막 · 3종 레이아웃 · 상단 제목 띠 · 1.5초 훅 · 무음 점프컷)와 가로 하이라이트 모음.

세로 쇼츠 (1080x1920)
  - 레이아웃 3종 (가로 원본일 때):
      · blur  : 흐린 배경 + 가로 원본 풀화면 (야방·브이로그 쇼츠 정석 — 현장·풍경 안 잘림)
      · crop  : 꽉 찬 9:16 세로 (YuNet 얼굴 자동 추적 crop_x)
      · split : 위쪽 40% 얼굴 줌 + 아래쪽 60% 풀화면 2분할
  - 원본이 이미 세로(휴대폰 방송)면 자르지 않고 1080x1920 에 맞춥니다
  - 자막 스타일 4종: variety(예능) / pop(도파민 팝) / vlog(감성 박스) / clean(심플)
  - 선택 옵션: 상단 제목 띠(title_bar), 맨 앞 1.5초 하이라이트 훅(hook), Silero VAD 무음 점프컷(jumpcut)
  - 소리는 -14 LUFS 로 맞추고, 자막은 같은 이름의 .srt 로도 저장
하이라이트 모음
  - 고른 구간을 시간 순서대로 1920x1080 조각으로 만든 뒤 이어 붙입니다 (조각 → 잇기, 두 단계로 나눔)
  - 조각마다 앞뒤 0.4초 페이드
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Callable

from . import assets, sfx, vision_ai
from .captions import (
    auto_title,
    is_power_word,
    relative,
    relative_rich,
    remap_rich,
    rich_to_tuples,
    shift_rich,
    write_srt,
)
from .hardware import Profile, encoder_args
from .media import run_ffmpeg

# 쇼츠·릴스·유튜브가 쓰는 기준 음량(-14 LUFS). 방송마다 들쭉날쭉한 소리를 맞춥니다
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"

FONT = "Malgun Gothic" if os.name == "nt" else "Noto Sans CJK KR"

SHORT_STYLES = ("variety", "pop", "vlog", "clean")
SHORT_LAYOUTS = ("blur", "crop", "split")
COLOR_LOOKS = {
    "none": "",
    "warm": "eq=contrast=1.06:saturation=1.18:gamma_r=1.04:gamma_b=0.96",        # 베트남 낮 여행·일상 웜톤
    "night": "eq=brightness=0.05:contrast=1.09:saturation=1.16",               # 야방·밤거리·로컬 선명 보정
}


# ---------- 자막 (ASS) ----------
def ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_escape(s: str) -> str:
    return s.replace("\\", "＼").replace("{", "(").replace("}", ")").replace("\n", " ")


def _wrap_title(title: str, max_line: int = 12) -> str:
    """상단 제목 띠가 길면 자연스럽게 2줄(\\N)로 나눕니다."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    if len(t) <= max_line:
        return ass_escape(t)
    words = t.split()
    if len(words) >= 2:
        best_i, best_diff = 1, 999
        for i in range(1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            d = abs(len(l1) - len(l2))
            if d < best_diff:
                best_diff, best_i = d, i
        return ass_escape(" ".join(words[:best_i])) + r"\N" + ass_escape(" ".join(words[best_i:]))
    mid = len(t) // 2
    return ass_escape(t[:mid]) + r"\N" + ass_escape(t[mid:])


def _format_words_line(words: list[dict], active_idx: int, style: str, first_slice: bool) -> str:
    """단어 목록에서 active_idx 번째 단어를 실시간 강조 태그로 꾸밉니다."""
    # ASS 색상은 &HBBGGRR& 순서
    if style == "pop":
        hi_color = "&H0000FFFF&"      # 형광 노랑
        pw_color = "&H0055FF88&"      # 형광 민트
        hi_scale = r"\fscx109\fscy109"
    elif style == "vlog":
        # BorderStyle=3(박스 자막)은 단어 크기를 키우면 박스 전체가 덜덜 떨리므로 색상만 깔끔하게 강조
        hi_color = "&H0070C2FF&"      # 따뜻한 오렌지
        pw_color = "&H0070C2FF&"
        hi_scale = ""
    else:  # variety (예능형)
        hi_color = "&H0000EAFF&"      # 선명한 예능 노랑
        pw_color = "&H004878FF&"      # 리액션·숫자 주황빨강
        hi_scale = r"\fscx105\fscy105"

    parts = []
    for i, w in enumerate(words):
        txt = ass_escape(w["word"])
        pw = is_power_word(w["word"])
        if i == active_idx:
            col = pw_color if (pw and style == "variety") else hi_color
            parts.append(f"{{\\c{col}{hi_scale}}}{txt}{{\\r}}")
        elif pw and style in ("variety", "pop"):
            parts.append(f"{{\\c{pw_color}}}{txt}{{\\r}}")
        else:
            parts.append(txt)

    prefix = ""
    if first_slice and style == "pop":
        prefix = r"{\fscx95\fscy95\t(0,70,\fscx104\fscy104)\t(70,130,\fscx100\fscy100)}"
    elif first_slice and style == "variety":
        prefix = r"{\fscx97\fscy97\t(0,60,\fscx102\fscy102)\t(60,110,\fscx100\fscy100)}"
    return prefix + " ".join(parts)


def _callout_for(cand: dict, lines: list[dict] | None = None) -> str:
    """피크 순간에 띄울 편집자 1인칭 드립 자막 (이모지 미사용)."""
    # 봉우리 앞뒤 3초에 실제로 한 말만 봅니다. 딱 맞는 게 없으면 아무것도 붙이지 않습니다
    peak = float(cand.get("peak", 0) or 0)
    txt = " ".join((ln.get("text") or "") for ln in (lines or [])
                   if float(ln.get("end", 0)) >= peak - 3 and float(ln.get("start", 0)) <= peak + 3)
    r = cand.get("reasons") or {}
    if any(k in txt for k in ("만원", "얼마예", "얼마에", "비싸", "바가지")):
        return "(이 가격 실화냐...)"
    if any(k in txt for k in ("죽은", "살아", "반전", "충격", "결국")):
        return "(분위기 급반전?!)"
    if any(k in txt for k in ("이쁘", "예쁘", "미인", "헌팅", "번호", "클럽", "술", "출근", "설레")):
        return "(텐션 급상승 ㄷㄷ)"
    if r.get("laugh", 0) >= 0.35 or "ㅋㅋ" in txt:
        return "(현장 초토화 ㅋㅋ)"
    if r.get("donation", 0) >= 0.4:
        return "(후원 터졌다!)"
    if r.get("chat", 0) >= 0.4:
        return "(채팅창 난리남)"
    if any(k in txt for k in ("실화", "미쳤")):
        return "(진짜라고?!)"
    return ""


def _intro_hook_for(cand: dict, lines: list[dict] | None = None) -> str:
    """쇼츠 첫 2초 시청자 이탈 방지용 도입부 후킹 멘트 (이모지 미사용)."""
    txt = " ".join((ln.get("text") or "") for ln in (lines or [])) or (cand.get("text") or "")
    r = cand.get("reasons") or {}
    if any(k in txt for k in ("반전", "죽은", "살아", "충격", "참사", "최악")):
        return "끝까지 보세요 (반전 주의)"
    if any(k in txt for k in ("이쁘", "예쁘", "고백", "키스", "뽀뽀", "번호", "여친", "좋아")):
        return "분위기 급반전 주의"
    if r.get("laugh", 0) >= 0.35 or "ㅋㅋ" in txt:
        return "웃음 참기 실패 구간"
    if any(k in txt for k in ("만원", "얼마", "비싸", "사기", "가격")):
        return "이 가격 실화냐..."
    return "놓치면 손해인 20초"


def write_ass(
    path: Path,
    lines: list,
    vertical: bool,
    font: str = FONT,
    style: str = "clean",
    title: str = "",
    total_dur: float = 0.0,
    hook_dur: float = 0.0,
    callout: tuple[float, float, str] | None = None,
    lower_third: str = "",
    outro: bool = False,
    intro_hook: str = "",
) -> None:
    """ASS 자막 및 경량 모션 그래픽(장소 배너·구독 아웃트로) 파일을 만듭니다."""
    if style not in SHORT_STYLES:
        style = "clean"

    if vertical:
        w, h = 1080, 1920
        if style == "pop":
            size, margin_v, outline, shadow, border, back = 98, 470, 9, 3, 1, "&H80000000"
        elif style == "vlog":
            size, margin_v, outline, shadow, border, back = 80, 430, 10, 0, 3, "&H96000000"
        elif style == "variety":
            size, margin_v, outline, shadow, border, back = 94, 460, 8, 2, 1, "&H78000000"
        else:
            size, margin_v, outline, shadow, border, back = 92, 520, 7, 1, 1, "&H64000000"
    else:
        w, h, size, margin_v, outline, shadow, border, back = 1920, 1080, 58, 70, 4, 1, 1, "&H64000000"

    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {w}\nPlayResY: {h}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        f"Style: Main,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,{back},-1,0,0,0,100,100,0,0,{border},{outline},{shadow},2,60,60,{margin_v},1\n"
        f"Style: TopTitle,{font},54,&H0000EAFF,&H00FFFFFF,&H00000000,&HC0101014,-1,0,0,0,100,100,1,0,3,10,0,8,70,70,115,1\n"
        f"Style: HookTag,{font},46,&H00FFFFFF,&H00FFFFFF,&H002F48E5,&H80000000,-1,0,0,0,100,100,1,0,3,10,0,8,70,70,295,1\n"
        f"Style: Callout,{font},52,&H0088FFAA,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,8,70,70,395,1\n"
        f"Style: IntroHook,{font},44,&H00FFFFFF,&H00FFFFFF,&H002424E6,&H90000000,-1,0,0,0,100,100,1,0,3,10,0,8,70,70,285,1\n"
        f"Style: LowerThird,{font},44,&H00FFFFFF,&H00FFFFFF,&H00D04020,&HB0121216,-1,0,0,0,100,100,1,0,3,10,0,1,60,60,260,1\n"
        f"Style: Outro,{font},54,&H00FFFFFF,&H00FFFFFF,&H002222E5,&H90000000,-1,0,0,0,100,100,2,0,3,14,0,2,60,60,220,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    ev: list[str] = []
    # 상단 제목 띠 (세로 쇼츠 + 제목이 있을 때)
    if vertical and title.strip():
        end_t = max(total_dur, 60.0)
        ev.append(f"Dialogue: 2,0:00:00.00,{ass_time(end_t)},TopTitle,,0,0,0,,{_wrap_title(title)}\n")
    # 맨 앞 1.5초 훅 예고 태그
    if vertical and hook_dur > 0.2:
        ev.append(f"Dialogue: 2,0:00:00.00,{ass_time(hook_dur)},HookTag,,0,0,0,,잠시 후 하이라이트\n")
    # 맨 앞 2초 도입부 후킹 배너 (1.5초 예고 훅이 없을 때)
    elif vertical and intro_hook.strip() and total_dur >= 4.0:
        ih_tag = r"{\fscx86\fscy86\t(0,110,\fscx104\fscy104)\t(110,200,\fscx100\fscy100)\fad(120,240)}"
        ev.append(f"Dialogue: 2,0:00:00.10,0:00:02.25,IntroHook,,0,0,0,,{ih_tag}  {ass_escape(intro_hook.strip())}  \n")
    # 피크 순간 편집자 1인칭 드립 자막
    if vertical and callout and callout[1] > callout[0] and callout[2].strip():
        cs, ce, ct = callout
        pop_tag = r"{\fscx85\fscy85\t(0,90,\fscx108\fscy108)\t(90,170,\fscx100\fscy100)}"
        ev.append(f"Dialogue: 1,{ass_time(cs)},{ass_time(ce)},Callout,,0,0,0,,{pop_tag}{ass_escape(ct)}\n")
    # 좌측 슬라이드 인 장소/화자 모션 배너 (로워서드)
    if vertical and lower_third.strip():
        lt_s = max(0.3, hook_dur + 0.2)
        lt_e = min(max(total_dur, lt_s + 3.5), lt_s + 3.8)
        lt_tag = r"{\move(-280,1640,70,1640,0,320)\fad(200,350)}"
        ev.append(f"Dialogue: 2,{ass_time(lt_s)},{ass_time(lt_e)},LowerThird,,0,0,0,,{lt_tag}LIVE | {ass_escape(lower_third.strip())}\n")
    # 마지막 2.2초 구독·좋아요 아웃트로 모션 카드
    if vertical and outro and total_dur >= 5.0:
        os_t = max(0.5, total_dur - 2.2)
        o_tag = r"{\fscx85\fscy85\t(0,160,\fscx105\fscy105)\t(160,260,\fscx100\fscy100)\fad(180,220)}"
        ev.append(f"Dialogue: 2,{ass_time(os_t)},{ass_time(total_dur)},Outro,,0,0,0,,{o_tag}구독 · 좋아요 알림설정\n")

    for item in lines:
        if isinstance(item, dict):
            s, e, t = float(item["start"]), float(item["end"]), item["text"]
            ws = item.get("words") or []
        else:
            s, e, t = float(item[0]), float(item[1]), item[2]
            ws = []
        if e <= s or not t.strip():
            continue
        if vertical and style != "clean" and ws:
            # 단어별 구간을 겹치지 않게 이어서 실시간 단어 강조
            for idx, wd in enumerate(ws):
                ws_s = max(s, float(wd["start"])) if idx > 0 else s
                ws_e = min(e, float(ws[idx + 1]["start"])) if idx + 1 < len(ws) else e
                if ws_e <= ws_s:
                    continue
                body_txt = _format_words_line(ws, idx, style, first_slice=(idx == 0))
                ev.append(f"Dialogue: 0,{ass_time(ws_s)},{ass_time(ws_e)},Main,,0,0,0,,{body_txt}\n")
        else:
            ev.append(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Main,,0,0,0,,{ass_escape(t)}\n")

    path.write_text(head + "".join(ev), encoding="utf-8")


# ---------- 화면 맞추기 ----------
def track_expr(track: list[tuple[float, float]], segs: list[tuple[float, float]], speed: float = 1.0) -> str:
    """얼굴 위치 기록(원본 구간 기준 초)을, 잘라 붙인 뒤의 시각에 맞춘 ffmpeg 수식으로 바꿉니다."""
    if not track:
        return ""
    ts, xs = [p[0] for p in track], [p[1] for p in track]

    def at(t: float) -> float:
        if t <= ts[0]:
            return xs[0]
        for i in range(1, len(ts)):
            if t <= ts[i]:
                return xs[i - 1] + (xs[i] - xs[i - 1]) * (t - ts[i - 1]) / max(1e-6, ts[i] - ts[i - 1])
        return xs[-1]

    terms, acc = [], 0.0
    for si, (ss, ee) in enumerate(segs):
        knots = [ss] + [t for t in ts if ss + 0.05 < t < ee - 0.05] + [ee]
        for t0, t1 in zip(knots, knots[1:]):
            o0, o1 = (acc + t0 - ss) / speed, (acc + t1 - ss) / speed
            x0, x1 = at(t0), at(t1)
            last = si == len(segs) - 1 and t1 == ee
            cond = f"gte(t,{o0:.3f})" + ("" if last else f"*lt(t,{o1:.3f})")
            terms.append(f"{cond}*({x0:.3f}{(x1 - x0) / max(1e-3, o1 - o0):+.4f}*(t-{o0:.3f}))")
        acc += ee - ss
    return "+".join(terms) if len(terms) <= 120 else ""


def vertical_filter(src_w: int, src_h: int, crop_x: float, track: str = "") -> str:
    if src_w > src_h:  # 가로 원본 → 9:16 으로 잘라내기
        cx = f"clip({track},0,1)" if track else f"{max(0.0, min(1.0, crop_x)):.3f}"
        return f"crop=w='trunc(ih*9/16/2)*2':h=ih:x='(iw-ow)*{cx}':y=0,scale=1080:1920:flags=lanczos,setsar=1"
    return ("scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def vertical_layout_graph(in_label: str, out_label: str, src_w: int, src_h: int, crop_x: float, layout: str,
                          track: str = "") -> str:
    """가로 원본에 대해 blur(흐린 배경+풀화면) / crop(꽉 찬 세로) / split(위 얼굴+아래 전체) 필터 그래프를 만듭니다."""
    if src_w <= src_h or layout == "crop":
        return f"[{in_label}]{vertical_filter(src_w, src_h, crop_x, track)}[{out_label}]"
    cx = max(0.0, min(1.0, crop_x))
    if layout == "split":
        return (
            f"[{in_label}]split=3[top0][bbg0][bfg0];"
            f"[top0]crop=w='min(iw,trunc(ih*1080/768/2)*2)':h=ih:x='(iw-ow)*{cx:.3f}':y=0,scale=1080:768:flags=lanczos,setsar=1[top];"
            f"[bbg0]scale=1080:1152:force_original_aspect_ratio=increase,crop=1080:1152,boxblur=24:2,eq=brightness=-0.15,setsar=1[bbg];"
            f"[bfg0]scale=1080:1152:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[bfg];"
            f"[bbg][bfg]overlay=(W-w)/2:(H-h)/2[bot];"
            f"[top][bot]vstack=inputs=2,setsar=1[{out_label}]"
        )
    # 기본 blur: 야방·브이로그 쇼츠 정석 (어두운 흐린 배경 + 선명한 가로 풀화면 중앙 배치)
    return (
        f"[{in_label}]split=2[bg0][fg0];"
        f"[bg0]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=28:2,eq=brightness=-0.12,setsar=1[bg];"
        f"[fg0]scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[{out_label}]"
    )


def horizontal_filter() -> str:
    return ("scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def compute_jump_keeps(
    vad_spans: list[dict] | None,
    a: float,
    b: float,
    pad: float = 0.18,
    min_gap: float = 0.65,
    max_segs: int = 18,
    lines: list[dict] | None = None,
) -> list[tuple[float, float]]:
    """구간 [a, b] 안에서 실제 발화 구간만 남겨 긴 정적(멍 때림)을 자동 압축합니다 (상대 시각).

    자막 대사(lines)가 충분하면 오토바이·길거리 소음에 속지 않도록 실제 대사 구간 기준으로
    1.0초 이상 대사 없는 공백을 컷하고, 대사가 없을 때는 Silero VAD 기준으로 컷합니다.
    """
    dur = max(0.1, b - a)
    if dur < 5.0:
        return [(0.0, dur)]
    src_spans = None
    if lines and len(lines) >= 2:
        src_spans = [{"start": float(ln["start"]), "end": float(ln["end"])} for ln in lines if float(ln["end"]) > float(ln["start"])]
        pad = max(pad, 0.22)
        min_gap = max(min_gap, 1.0)
    elif vad_spans:
        src_spans = vad_spans
    if not src_spans:
        return [(0.0, dur)]
    raw: list[list[float]] = []
    for sp in src_spans:
        s, e = float(sp["start"]), float(sp["end"])
        if e <= a or s >= b:
            continue
        rs = max(0.0, s - a - pad)
        re_ = min(dur, e - a + pad)
        if re_ - rs < 0.2:
            continue
        if raw and rs <= raw[-1][1] + min_gap:
            raw[-1][1] = max(raw[-1][1], re_)
        else:
            raw.append([rs, re_])
    if not raw:
        return [(0.0, dur)]
    # 너무 잘게 쪼개지지 않게 max_segs 초과 시 가장 짧은 틈부터 합침
    while len(raw) > max_segs:
        gaps = [raw[i + 1][0] - raw[i][1] for i in range(len(raw) - 1)]
        idx = int(min(range(len(gaps)), key=lambda i: gaps[i]))
        raw[idx][1] = raw[idx + 1][1]
        raw.pop(idx + 1)
    kept_dur = sum(x[1] - x[0] for x in raw)
    # 유지 비율이 너무 낮거나(오탐 방지) 줄어든 시간이 1초 미만이면 원본 그대로
    if kept_dur < max(4.0, dur * 0.30) or (dur - kept_dur) < 1.0:
        return [(0.0, dur)]
    return [(round(x[0], 2), round(x[1], 2)) for x in raw]


_FILLER_ONLY = {
    "어", "음", "그", "저", "저기", "아", "에", "으음", "어어", "그게", "뭐지", "잠시만",
    "어...", "음...", "그...", "저...", "아...",
}


def detect_ng_cuts(lines: list[dict] | None) -> list[list[float]]:
    """Ghost Editor 컨셉 — 단독 필러("어..", "음..") 및 말더듬 재시작 NG 구간을 자동 감지합니다."""
    if not lines or len(lines) < 2:
        return []
    cuts: list[list[float]] = []
    for i, ln in enumerate(lines):
        txt = re.sub(r"[,.!?~…\s]+", "", (ln.get("text") or "").strip())
        s, e = float(ln.get("start", 0)), float(ln.get("end", 0))
        if e - s < 0.25:
            continue
        # 1) 의미 없는 단독 필러 ("어", "음", "그" 등)
        if txt in _FILLER_ONLY:
            cuts.append([round(s, 2), round(e, 2)])
            continue
        # 2) 말더듬 재시작: 바로 다음 문장이 같은 4글자 이상으로 다시 시작하면 앞쪽 버벅임 구간 제거
        if i + 1 < len(lines) and len(txt) >= 4:
            nxt_txt = re.sub(r"[,.!?~…\s]+", "", (lines[i + 1].get("text") or "").strip())
            if len(nxt_txt) >= len(txt) and nxt_txt.startswith(txt[:4]) and (float(lines[i + 1]["start"]) - e) <= 1.2:
                cuts.append([round(s, 2), round(e, 2)])
    return cuts


def subtract_cuts(keeps: list[tuple[float, float]], cuts: list | None, a: float) -> list[tuple[float, float]]:
    """유지 구간(keeps, 상대 초)에서 사용자가 중간에 잘라낸 구간(cuts, 원본 초)을 뺍니다."""
    if not cuts or not keeps:
        return keeps
    rel_cuts: list[tuple[float, float]] = []
    for item in cuts:
        try:
            cs, ce = float(item[0]) - a, float(item[1]) - a
        except (TypeError, ValueError, IndexError):
            continue
        if ce - cs >= 0.2:
            rel_cuts.append((cs, ce))
    if not rel_cuts:
        return keeps
    pieces = list(keeps)
    for cs, ce in rel_cuts:
        nxt: list[tuple[float, float]] = []
        for ks, ke in pieces:
            if ce <= ks or cs >= ke:
                nxt.append((ks, ke))
                continue
            if ks < cs:
                nxt.append((ks, cs))
            if ce < ke:
                nxt.append((ce, ke))
        pieces = nxt
    pieces = [(round(s, 2), round(e, 2)) for s, e in pieces if e - s >= 0.25]
    if not pieces or sum(e - s for s, e in pieces) < 1.0:
        return keeps
    return pieces


def _scale_rich(lines: list[dict], speed: float) -> list[dict]:
    if abs(speed - 1.0) < 0.02:
        return lines
    out = []
    for ln in lines:
        ws = [
            {"start": round(w["start"] / speed, 2), "end": round(w["end"] / speed, 2), "word": w["word"]}
            for w in (ln.get("words") or [])
        ]
        out.append({
            "start": round(ln["start"] / speed, 2),
            "end": round(ln["end"] / speed, 2),
            "text": ln["text"],
            "words": ws,
        })
    return out


def _map_t(t: float, keeps: list[tuple[float, float]]) -> float:
    acc = 0.0
    for ks, ke in keeps:
        if t <= ks:
            return acc
        if t <= ke:
            return acc + (t - ks)
        acc += ke - ks
    return acc


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', " ", s).strip()
    return re.sub(r"\s+", " ", s)[:60] or "unicut"


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}h{t % 3600 // 60:02d}m{t % 60:02d}s" if t >= 3600 else f"{t // 60:02d}m{t % 60:02d}s"


# ---------- 만들기 ----------
def render_short(
    src: str,
    cand: dict,
    lines: list[dict],
    src_w: int,
    src_h: int,
    out_path: Path,
    work: Path,
    profile: Profile,
    subtitles: bool,
    on_progress: Callable[[float], None],
    should_stop: Callable[[], bool],
    style: str = "variety",
    layout: str = "blur",
    title_bar: bool = True,
    hook: bool = False,
    jumpcut: bool = False,
    vad_spans: list[dict] | None = None,
    color_look: str = "warm",
    peak_zoom: bool = False,
    callout_on: bool = True,
    use_sfx: bool = False,
    bgm_path: str = "",
    font_id: str = "system",
    bgm_id: str = "",
) -> None:
    if style not in SHORT_STYLES:
        style = "variety"
    if layout not in SHORT_LAYOUTS:
        layout = "blur"
    if color_look not in COLOR_LOOKS:
        color_look = "none"

    a, b = float(cand["start"]), float(cand["end"])
    dur = max(1.0, b - a)
    rich = relative_rich(lines, a)
    peak_rel = max(0.0, min(dur, float(cand.get("peak", a + dur * 0.5)) - a))

    edit_ops = cand.get("edit_ops") if isinstance(cand.get("edit_ops"), dict) else {}
    user_cuts = list(edit_ops.get("cuts") or [])
    if edit_ops.get("ng_cut"):
        user_cuts.extend(detect_ng_cuts(lines))
    speed = max(0.75, min(2.0, float(edit_ops.get("speed") or 1.0)))
    user_sfx = edit_ops.get("sfx") or []
    denoise = bool(edit_ops.get("denoise"))
    bright_adj = float(edit_ops.get("bright") or 0.0)
    sharpen = bool(edit_ops.get("sharpen"))
    lower_third = str(edit_ops.get("lower_third") or "").strip()
    outro_on = bool(edit_ops.get("outro"))

    # 1) 대사/무음 자동 점프컷 + 사용자가 중간에 잘라낸 구간(cuts) 제외
    keeps = compute_jump_keeps(vad_spans, a, b, lines=lines) if jumpcut else [(0.0, dur)]
    keeps = subtract_cuts(keeps, user_cuts, a)
    trimmed = len(keeps) > 1 or (keeps[0][0] > 0.05 or keeps[0][1] < dur - 0.05)
    peak_out = _map_t(peak_rel, keeps) if trimmed else peak_rel
    if trimmed:
        rich = remap_rich(rich, keeps)

    # 2) 맨 앞 1.5초 하이라이트 훅 계산
    segs: list[tuple[float, float]] = []
    hook_dur = 0.0
    if hook and dur >= 8.0:
        h_s = max(0.0, min(dur - 1.5, peak_rel - 0.75))
        h_e = min(dur, h_s + 1.5)
        if h_e - h_s >= 0.8:
            hook_dur = round(h_e - h_s, 2)
            segs.append((round(h_s, 2), round(h_e, 2)))
            rich = shift_rich(rich, hook_dur)
            peak_out += hook_dur
    segs.extend(keeps)

    raw_total_dur = sum(e - s for s, e in segs)
    # 배속 적용 시 타임라인 시각 일괄 보정
    if abs(speed - 1.0) >= 0.02:
        rich = _scale_rich(rich, speed)
        hook_dur = round(hook_dur / speed, 2)
        peak_out = peak_out / speed
    final_dur = max(0.8, raw_total_dur / speed)

    # 무료 한글 폰트 준비 (작업 폴더로 복사 후 fontsdir=. 사용 → 윈도우 경로 콜론 오류 방지)
    font_family, font_file = assets.ensure_font(font_id)
    use_fontsdir = False
    if font_file is not None and font_file.is_file():
        try:
            dst_font = work / font_file.name
            if not dst_font.exists():
                shutil.copy2(font_file, dst_font)
            use_fontsdir = True
        except OSError:
            font_family = FONT

    title_txt = auto_title(cand, lines) if title_bar else ""
    callout = None
    if callout_on and final_dur >= 5.0 and style in ("variety", "pop"):
        cs = max(hook_dur + 0.3, peak_out - 0.5)
        ce = min(final_dur - 0.4, cs + 2.2)
        if ce - cs >= 0.8:
            callout = (round(cs, 2), round(ce, 2), _callout_for(cand, lines))

    # 3) 자막 ASS 및 모션 그래픽 생성
    intro_hook_txt = _intro_hook_for(cand, lines) if (callout_on and hook_dur <= 0.2 and style in ("variety", "pop")) else ""
    ass_name = ""
    need_ass = (subtitles and bool(rich)) or bool(title_txt) or (hook_dur > 0.2) or (callout is not None) or bool(lower_third) or outro_on or bool(intro_hook_txt)
    if need_ass:
        ass = work / f"short_{cand['id']}.ass"
        write_ass(
            ass,
            rich if subtitles else [],
            vertical=True,
            font=font_family,
            style=style,
            title=title_txt,
            total_dur=final_dur,
            hook_dur=hook_dur,
            callout=callout,
            lower_third=lower_third,
            outro=outro_on,
            intro_hook=intro_hook_txt,
        )
        ass_name = ass.name

    # 4) 추가 입력 (타임라인 효과음 최대 10개 + 자동 팝 효과음 + 무료 내장/외부 BGM)
    inputs_args = ["-ss", f"{a:.2f}", "-t", f"{dur:.2f}", "-i", str(Path(src).resolve())]
    next_idx = 1
    sfx_tracks: list[tuple[int, int, float]] = []  # (input_idx, delay_ms, volume)

    if use_sfx:
        try:
            sfx_file = sfx.ensure_pop_sfx()
            hit_t = hook_dur if hook_dur > 0.2 else max(0.2, peak_out - 0.3)
            ms = int(round(max(0.0, min(final_dur - 0.2, hit_t)) * 1000))
            inputs_args += ["-i", str(sfx_file.resolve())]
            sfx_tracks.append((next_idx, ms, 0.35))
            next_idx += 1
            # 점프컷/중간자르기로 컷 전환이 생겼으면 최대 2군데에 부드러운 전환음(whoosh) 자동 추가
            if len(segs) >= 2:
                wf = sfx.ensure_sfx("whoosh")
                acc_t = 0.0
                added_w = 0
                for seg_i, (ss, ee) in enumerate(segs[:-1]):
                    acc_t += (ee - ss) / speed
                    if 0.6 <= acc_t <= final_dur - 0.6 and added_w < 2:
                        inputs_args += ["-i", str(wf.resolve())]
                        sfx_tracks.append((next_idx, int(round(acc_t * 1000)), 0.22))
                        next_idx += 1
                        added_w += 1
        except Exception:
            pass

    for ev in user_sfx[:10]:
        try:
            sid = str(ev.get("id") or "pop")
            t_orig = float(ev.get("t", a))
            vol = max(0.1, min(1.0, float(ev.get("vol", 0.45))))
            t_rel = max(0.0, min(dur, t_orig - a))
            t_mapped = (_map_t(t_rel, keeps) if trimmed else t_rel) + (hook_dur * speed)
            t_final = t_mapped / speed
            if 0.0 <= t_final <= final_dur - 0.1:
                sf = sfx.ensure_sfx(sid)
                inputs_args += ["-i", str(sf.resolve())]
                sfx_tracks.append((next_idx, int(round(t_final * 1000)), vol))
                next_idx += 1
        except Exception:
            continue

    bgm_idx = None
    resolved_bgm: Path | None = None
    if bgm_path:
        bp = Path(bgm_path)
        if bp.is_file():
            resolved_bgm = bp
        elif bp.is_dir():
            # BGM 폴더 지정 시 폴더 내 mp3/wav/m4a/ogg 중 후보 ID 기준으로 자동 랜덤 매칭
            tracks = sorted(f for f in bp.iterdir() if f.is_file() and f.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac"))
            if tracks:
                resolved_bgm = tracks[int(cand.get("id") or 0) % len(tracks)]
    elif bgm_id:
        try:
            resolved_bgm = sfx.ensure_bgm(bgm_id)
        except Exception:
            resolved_bgm = None
    if resolved_bgm is not None:
        inputs_args += ["-stream_loop", "-1", "-i", str(resolved_bgm.resolve())]
        bgm_idx = next_idx
        next_idx += 1

    # 5) filter_complex 조립 (세그먼트 → 배속 → 3종 세로 레이아웃 → 색보정 → 피크 팝 줌인 → ASS → 페이드)
    fc_parts: list[str] = []
    if len(segs) == 1 and segs[0][0] <= 0.01 and abs(segs[0][1] - dur) <= 0.05:
        v_in, a_in = "0:v", "0:a"
    else:
        cat_inputs = []
        for idx, (ss, ee) in enumerate(segs):
            sdur = max(0.05, ee - ss)
            fc_parts.append(f"[0:v]trim=start={ss:.2f}:end={ee:.2f},setpts=PTS-STARTPTS[vs{idx}]")
            # 중급 편집자 디테일: 컷 경계마다 0.03초 오디오 마이크로 페이드로 '틱!' 끊김 잡음 100% 제거
            af_fade = f",afade=t=in:st=0:d=0.03,afade=t=out:st={max(0.0, sdur - 0.03):.2f}:d=0.03" if sdur >= 0.12 else ""
            fc_parts.append(f"[0:a]atrim=start={ss:.2f}:end={ee:.2f},asetpts=PTS-STARTPTS{af_fade}[as{idx}]")
            cat_inputs.append(f"[vs{idx}][as{idx}]")
        fc_parts.append(f"{''.join(cat_inputs)}concat=n={len(segs)}:v=1:a=1[vseg][aseg]")
        v_in, a_in = "vseg", "aseg"

    if abs(speed - 1.0) >= 0.02:
        fc_parts.append(f"[{v_in}]setpts=PTS/{speed:.4f}[vspd]")
        fc_parts.append(f"[{a_in}]atempo={speed:.4f}[aspd]")
        v_in, a_in = "vspd", "aspd"

    # 얼굴이 잡힌 후보는 고정 위치 대신 얼굴을 따라갑니다. 사람이 위치를 직접 정했으면(track=False) 그대로 둡니다
    track = ""
    if layout == "crop" and src_w > src_h and (cand.get("reasons") or {}).get("face_crop") and edit_ops.get("track", True):
        track = track_expr(vision_ai.face_track(src, a, b, src_w, src_h), segs, speed)
    fc_parts.append(vertical_layout_graph(v_in, "vlay", src_w, src_h, float(cand.get("crop_x", 0.5)), layout, track))
    cur_v = "vlay"

    look_f = COLOR_LOOKS.get(color_look, "")
    extra_vf = []
    if look_f:
        extra_vf.append(look_f)
    if abs(bright_adj) >= 0.01:
        extra_vf.append(f"eq=brightness={bright_adj:.2f}")
    if sharpen:
        extra_vf.append("unsharp=5:5:0.7:3:3:0.3")
    if extra_vf:
        fc_parts.append(f"[{cur_v}]{','.join(extra_vf)}[vcol]")
        cur_v = "vcol"

    if peak_zoom and final_dur >= 4.0:
        zs = max(hook_dur + 0.2, peak_out - 0.7)
        ze = min(final_dur - 0.3, zs + 1.6)
        zoom_conds = []
        if ze - zs >= 0.6:
            zoom_conds.append(f"between(t,{zs:.2f},{ze:.2f})")
        # 컷 전환이 여러 번 있으면 리듬감 있게 중간 컷 직후 1.2초 추가 줌 펀치
        if len(segs) >= 2:
            cut_t = (segs[0][1] - segs[0][0]) / speed
            if 1.0 <= cut_t <= final_dur - 1.5 and abs(cut_t - zs) > 2.2:
                zoom_conds.append(f"between(t,{cut_t:.2f},{min(final_dur - 0.3, cut_t + 1.2):.2f})")
        if zoom_conds:
            cond_expr = "+".join(zoom_conds)
            # 피크 시작 0.32초간 미세 임팩트 쉐이크(타격감) + 줌인 결합
            sh_end = min(final_dur - 0.3, zs + 0.32)
            ox = f"if(between(t,{zs:.2f},{sh_end:.2f}),round(10*sin(t*75)),0)"
            oy = f"if(between(t,{zs:.2f},{sh_end:.2f}),round(8*cos(t*90)),0)"
            fc_parts.append(
                f"[{cur_v}]split=2[vnorm][vz0];"
                f"[vz0]scale=1232:2190:flags=lanczos,crop=1080:1920:(iw-1080)/2:(ih-1920)/2[vz];"
                f"[vnorm][vz]overlay='{ox}':'{oy}':enable='{cond_expr}'[vzoomed]"
            )
            cur_v = "vzoomed"

    if ass_name:
        ass_f = f"ass={ass_name}:fontsdir=." if use_fontsdir else f"ass={ass_name}"
        post_v = f"{ass_f},fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.0, final_dur - 0.35):.2f}:d=0.35"
    else:
        post_v = f"fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.0, final_dur - 0.35):.2f}:d=0.35"
    fc_parts.append(f"[{cur_v}]{post_v}[vout]")

    # 6) 오디오 체인 (선택적 잡음 제거 → -14 LUFS → 선택적 BGM 오토 덕킹 → 타임라인 다중 효과음 → 페이드)
    denoise_f = "highpass=f=90,afftdn=nf=-22," if denoise else ""
    fc_parts.append(f"[{a_in}]aresample=48000,aformat=channel_layouts=stereo,{denoise_f}{LOUDNORM}[amain]")
    cur_a = "amain"
    if bgm_idx is not None:
        fc_parts.append(f"[{cur_a}]asplit=2[am_out][am_sc]")
        fc_parts.append(
            f"[{bgm_idx}:a]atrim=0:{final_dur:.2f},asetpts=PTS-STARTPTS,"
            "aresample=48000,aformat=channel_layouts=stereo,volume=0.18[bgm0]"
        )
        fc_parts.append("[bgm0][am_sc]sidechaincompress=threshold=0.04:ratio=6:attack=30:release=350[bgm_duck]")
        fc_parts.append("[am_out][bgm_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[abgm]")
        cur_a = "abgm"
    if sfx_tracks:
        mix_labels = [f"[{cur_a}]"]
        for k, (in_idx, ms, vol) in enumerate(sfx_tracks):
            lbl = f"sfx{k}"
            fc_parts.append(f"[{in_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol:.2f},adelay={ms}|{ms}[{lbl}]")
            mix_labels.append(f"[{lbl}]")
        fc_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0[asfx]")
        cur_a = "asfx"
    fc_parts.append(f"[{cur_a}]afade=t=in:st=0:d=0.25,afade=t=out:st={max(0.0, final_dur - 0.35):.2f}:d=0.35[aout]")

    run_ffmpeg(
        [
            *inputs_args,
            "-filter_complex", ";".join(fc_parts),
            "-map", "[vout]", "-map", "[aout]", "-r", "30",
            *encoder_args(profile.encoder), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart",
            str(out_path.resolve()),
        ],
        final_dur, on_progress, should_stop, cwd=work, what="쇼츠 만들기",
    )
    if rich:
        write_srt(out_path.with_suffix(".srt"), rich_to_tuples(rich))


def render_part(src: str, cand: dict, lines: list[dict], out_path: Path, work: Path, profile: Profile, subtitles: bool,
                on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    a, b = float(cand["start"]), float(cand["end"])
    dur = b - a
    rel = relative(lines, a)
    vf = horizontal_filter()
    if subtitles and rel:
        ass = work / f"part_{cand['id']}.ass"
        write_ass(ass, rel, vertical=False)
        vf += f",ass={ass.name}"
    vf += f",fade=t=in:st=0:d=0.4,fade=t=out:st={max(0, dur - 0.4):.2f}:d=0.4"
    af = f"{LOUDNORM},afade=t=in:st=0:d=0.4,afade=t=out:st={max(0, dur - 0.4):.2f}:d=0.4"
    # 조각을 같은 설정으로 만들어야 이어 붙일 때 다시 인코딩하지 않아도 됩니다
    run_ffmpeg(["-ss", f"{a:.2f}", "-t", f"{dur:.2f}", "-i", str(Path(src).resolve()),
                "-vf", vf, "-af", af, "-r", "30", *encoder_args(profile.encoder), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", str(out_path.resolve())],
               dur, on_progress, should_stop, cwd=work, what="하이라이트 조각 만들기")


def concat(parts: list[Path], out_path: Path, work: Path, total: float,
           on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst.resolve()), "-c", "copy", "-movflags", "+faststart",
                str(out_path.resolve())], total, on_progress, should_stop, cwd=work, what="하이라이트 이어 붙이기")


def make_preview(src: str, info: dict, out_path: Path, profile: Profile,
                 on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> None:
    """화면에서 돌려볼 미리보기 영상.

    이미 브라우저가 바로 재생할 수 있는 H.264 + AAC/MP3 (1080p 이하) 영상인데 컨테이너만 mpegts(.ts 등)인 경우
    재인코딩 대신 `-c copy` 고속 재포장으로 수 초 안에 끝냅니다 (6시간 방송 47분 → 약 5~10초).
    """
    tmp = out_path.with_suffix(".tmp.mp4")
    can_remux = (
        info.get("vcodec") == "h264"
        and info.get("acodec") in ("aac", "mp3", "")
        and max(int(info.get("width") or 0), int(info.get("height") or 0)) <= 1920
    )
    if can_remux:
        try:
            remux_args = ["-i", str(Path(src).resolve()), "-c", "copy", "-movflags", "+faststart"]
            if info.get("acodec") == "aac":
                remux_args = ["-i", str(Path(src).resolve()), "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"]
            run_ffmpeg([*remux_args, str(tmp.resolve())],
                       info["duration"], on_progress, should_stop, what="미리보기 고속 변환")
            tmp.replace(out_path)
            return
        except Exception:
            tmp.unlink(missing_ok=True)

    vf = "scale=-2:480" if info["width"] >= info["height"] else "scale=480:-2"
    enc = (["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-tune", "fastdecode"]
           if profile.encoder == "libx264" else encoder_args(profile.encoder, "fast"))
    run_ffmpeg(["-i", str(Path(src).resolve()), "-vf", vf + ",fps=30", *enc, "-pix_fmt", "yuv420p",
                "-g", "60",  # 2초마다 키프레임 → 넘겨볼 때 바로바로
                "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp.resolve())],
               info["duration"], on_progress, should_stop, what="미리보기 영상 만들기")
    tmp.replace(out_path)
