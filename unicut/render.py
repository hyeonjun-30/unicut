"""영상 만들기 — 세로 쇼츠(예능/팝/브이로그 자막 · 3종 레이아웃 · 상단 제목 띠 · 1.5초 훅 · 무음 점프컷)와 가로 하이라이트 모음.

세로 쇼츠 (1080x1920)
  - 레이아웃 3종 (가로 원본일 때):
      · blur  : 흐린 배경 + 가로 원본 풀화면 (코이티비·깜비 야방/브이로그 정석 — 현장·풍경 안 잘림)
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
from pathlib import Path
from typing import Callable

from . import sfx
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
        hi_scale = r"\fscx114\fscy114"
    elif style == "vlog":
        hi_color = "&H0070C2FF&"      # 따뜻한 오렌지
        pw_color = "&H0070C2FF&"
        hi_scale = r"\fscx104\fscy104"
    else:  # variety (코이티비·예능)
        hi_color = "&H0000EAFF&"      # 선명한 예능 노랑
        pw_color = "&H004878FF&"      # 리액션·숫자 주황빨강
        hi_scale = r"\fscx110\fscy110"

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
        prefix = r"{\fscx92\fscy92\t(0,75,\fscx106\fscy106)\t(75,140,\fscx100\fscy100)}"
    elif first_slice and style == "variety":
        prefix = r"{\fscx96\fscy96\t(0,65,\fscx103\fscy103)\t(65,120,\fscx100\fscy100)}"
    return prefix + " ".join(parts)


def _callout_for(cand: dict) -> str:
    """피크 순간에 띄울 코이티비·예능형 괄호 추임새 자막 (이모지 미사용)."""
    r = cand.get("reasons") or {}
    if r.get("laugh", 0) >= 0.35:
        return "[웃음 폭발]"
    if r.get("donation", 0) >= 0.4:
        return "[후원 터짐]"
    if r.get("chat", 0) >= 0.4:
        return "[채팅창 난리]"
    if r.get("excite", 0) >= 0.35:
        return "[현장 텐션 폭발]"
    return "[하이라이트!]"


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
) -> None:
    """ASS 자막 파일을 만듭니다. 기존 (s, e, text) 튜플과 단어 타이밍 dict 리스트를 모두 지원합니다."""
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
        f"Style: TopTitle,{font},66,&H0000EAFF,&H00FFFFFF,&H00000000,&HB0121216,-1,0,0,0,100,100,1,0,3,14,0,8,70,70,130,1\n"
        f"Style: HookTag,{font},50,&H00FFFFFF,&H00FFFFFF,&H002F48E5,&H80000000,-1,0,0,0,100,100,1,0,3,12,0,8,70,70,330,1\n"
        f"Style: Callout,{font},56,&H0088FFAA,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,8,70,70,410,1\n\n"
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
    # 피크 순간 예능 괄호 추임새 자막
    if vertical and callout and callout[1] > callout[0] and callout[2].strip():
        cs, ce, ct = callout
        pop_tag = r"{\fscx85\fscy85\t(0,90,\fscx108\fscy108)\t(90,170,\fscx100\fscy100)}"
        ev.append(f"Dialogue: 1,{ass_time(cs)},{ass_time(ce)},Callout,,0,0,0,,{pop_tag}{ass_escape(ct)}\n")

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
def vertical_filter(src_w: int, src_h: int, crop_x: float) -> str:
    if src_w > src_h:  # 가로 원본 → 9:16 으로 잘라내기
        cx = max(0.0, min(1.0, crop_x))
        return f"crop=w='trunc(ih*9/16/2)*2':h=ih:x='(iw-ow)*{cx:.3f}':y=0,scale=1080:1920:flags=lanczos,setsar=1"
    return ("scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def vertical_layout_graph(in_label: str, out_label: str, src_w: int, src_h: int, crop_x: float, layout: str) -> str:
    """가로 원본에 대해 blur(흐린 배경+풀화면) / crop(꽉 찬 세로) / split(위 얼굴+아래 전체) 필터 그래프를 만듭니다."""
    if src_w <= src_h or layout == "crop":
        return f"[{in_label}]{vertical_filter(src_w, src_h, crop_x)}[{out_label}]"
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
    # 기본 blur: 야방·코이티비·깜비 브이로그 정석 (어두운 흐린 배경 + 선명한 가로 풀화면 중앙 배치)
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
    min_gap: float = 0.70,
    max_segs: int = 16,
) -> list[tuple[float, float]]:
    """구간 [a, b] 안에서 Silero VAD 발화 구간만 남겨 0.7초 이상 긴 정적을 압축합니다 (상대 시각)."""
    dur = max(0.1, b - a)
    if not vad_spans or dur < 5.0:
        return [(0.0, dur)]
    raw: list[list[float]] = []
    for sp in vad_spans:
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
    if kept_dur < max(4.0, dur * 0.4) or (dur - kept_dur) < 1.0:
        return [(0.0, dur)]
    return [(round(x[0], 2), round(x[1], 2)) for x in raw]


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

    # 1) 무음 자동 점프컷 계산
    keeps = compute_jump_keeps(vad_spans, a, b) if jumpcut else [(0.0, dur)]
    peak_out = peak_rel
    if len(keeps) > 1 or (keeps[0][0] > 0.05 or keeps[0][1] < dur - 0.05):
        rich = remap_rich(rich, keeps)
        # 피크 시각도 점프컷 타임라인으로 매핑
        acc = 0.0
        for ks, ke in keeps:
            if peak_rel <= ks:
                break
            if peak_rel <= ke:
                acc += peak_rel - ks
                break
            acc += ke - ks
        peak_out = acc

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

    final_dur = sum(e - s for s, e in segs)
    title_txt = auto_title(cand, lines) if title_bar else ""
    callout = None
    if callout_on and final_dur >= 5.0 and style in ("variety", "pop"):
        cs = max(hook_dur + 0.3, peak_out - 0.5)
        ce = min(final_dur - 0.4, cs + 2.2)
        if ce - cs >= 0.8:
            callout = (round(cs, 2), round(ce, 2), _callout_for(cand))

    # 3) 자막 ASS 생성
    ass_name = ""
    need_ass = (subtitles and bool(rich)) or bool(title_txt) or (hook_dur > 0.2) or (callout is not None)
    if need_ass:
        ass = work / f"short_{cand['id']}.ass"
        write_ass(
            ass,
            rich if subtitles else [],
            vertical=True,
            style=style,
            title=title_txt,
            total_dur=final_dur,
            hook_dur=hook_dur,
            callout=callout,
        )
        ass_name = ass.name

    # 4) 추가 입력 (내장 무료 팝 효과음, 사용자 BGM 파일)
    inputs_args = ["-ss", f"{a:.2f}", "-t", f"{dur:.2f}", "-i", str(Path(src).resolve())]
    next_idx = 1
    sfx_idx = None
    bgm_idx = None
    if use_sfx:
        try:
            sfx_file = sfx.ensure_pop_sfx()
            inputs_args += ["-i", str(sfx_file.resolve())]
            sfx_idx = next_idx
            next_idx += 1
        except Exception:
            sfx_idx = None
    if bgm_path and Path(bgm_path).is_file():
        inputs_args += ["-stream_loop", "-1", "-i", str(Path(bgm_path).resolve())]
        bgm_idx = next_idx
        next_idx += 1

    # 5) filter_complex 조립 (세그먼트 → 3종 세로 레이아웃 → 색보정 → 피크 팝 줌인 → ASS → 페이드)
    fc_parts: list[str] = []
    if len(segs) == 1 and segs[0][0] <= 0.01 and abs(segs[0][1] - dur) <= 0.05:
        v_in, a_in = "0:v", "0:a"
    else:
        cat_inputs = []
        for idx, (ss, ee) in enumerate(segs):
            fc_parts.append(f"[0:v]trim=start={ss:.2f}:end={ee:.2f},setpts=PTS-STARTPTS[vs{idx}]")
            fc_parts.append(f"[0:a]atrim=start={ss:.2f}:end={ee:.2f},asetpts=PTS-STARTPTS[as{idx}]")
            cat_inputs.append(f"[vs{idx}][as{idx}]")
        fc_parts.append(f"{''.join(cat_inputs)}concat=n={len(segs)}:v=1:a=1[vseg][aseg]")
        v_in, a_in = "vseg", "aseg"

    fc_parts.append(vertical_layout_graph(v_in, "vlay", src_w, src_h, float(cand.get("crop_x", 0.5)), layout))
    cur_v = "vlay"

    # 현지 감성 색보정 (warm / night)
    look_f = COLOR_LOOKS.get(color_look, "")
    if look_f:
        fc_parts.append(f"[{cur_v}]{look_f}[vcol]")
        cur_v = "vcol"

    # 피크 순간 임팩트 팝 줌인 (오버레이 방식 — 해상도 불변, 100% 안정)
    if peak_zoom and final_dur >= 4.0:
        zs = max(hook_dur + 0.2, peak_out - 0.7)
        ze = min(final_dur - 0.3, zs + 1.6)
        if ze - zs >= 0.6:
            fc_parts.append(
                f"[{cur_v}]split=2[vnorm][vz0];"
                f"[vz0]scale=1232:2190:flags=lanczos,crop=1080:1920:(iw-1080)/2:(ih-1920)/2[vz];"
                f"[vnorm][vz]overlay=0:0:enable='between(t,{zs:.2f},{ze:.2f})'[vzoomed]"
            )
            cur_v = "vzoomed"

    post_v = f"ass={ass_name}," if ass_name else ""
    post_v += f"fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.0, final_dur - 0.35):.2f}:d=0.35"
    fc_parts.append(f"[{cur_v}]{post_v}[vout]")

    # 6) 오디오 체인 (-14 LUFS → 선택적 BGM 오토 덕킹 → 선택적 피크 팝 효과음 → 페이드)
    fc_parts.append(f"[{a_in}]aresample=48000,aformat=channel_layouts=stereo,{LOUDNORM}[amain]")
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
    if sfx_idx is not None:
        hit_t = hook_dur if hook_dur > 0.2 else max(0.2, peak_out - 0.3)
        ms = int(round(max(0.0, min(final_dur - 0.2, hit_t)) * 1000))
        fc_parts.append(f"[{sfx_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.35,adelay={ms}|{ms}[sfx0]")
        fc_parts.append(f"[{cur_a}][sfx0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[asfx]")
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
    """화면에서 돌려볼 가벼운 영상 (짧은 쪽 480픽셀). 원본은 그대로 두고 결과물은 원본으로 만듭니다."""
    vf = "scale=-2:480" if info["width"] >= info["height"] else "scale=480:-2"
    enc = (["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-tune", "fastdecode"]
           if profile.encoder == "libx264" else encoder_args(profile.encoder, "fast"))
    tmp = out_path.with_suffix(".tmp.mp4")
    run_ffmpeg(["-i", str(Path(src).resolve()), "-vf", vf + ",fps=30", *enc, "-pix_fmt", "yuv420p",
                "-g", "60",  # 2초마다 키프레임 → 넘겨볼 때 바로바로
                "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp.resolve())],
               info["duration"], on_progress, should_stop, what="미리보기 영상 만들기")
    tmp.replace(out_path)
