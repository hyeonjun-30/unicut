"""편집 프로그램용 XML 내보내기 — FCP7 XMEML v5 (Premiere Pro · DaVinci Resolve 호환).

추가 외부 라이브러리 없이 파이썬 표준 xml.etree.ElementTree 만으로 생성합니다.
  - 원본 영상 파일 경로를 그대로 연결하므로 재인코딩 없이 0.1초 만에 생성됩니다.
  - 고른(picked=1) 쇼츠·하이라이트 구간을 타임라인 컷으로 배치하고,
    각 클립에 순위·이유·웃음/BGM 태그·대표 자막을 마커로 기록합니다.
"""
from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path


def _file_url(path: Path) -> str:
    p = path.resolve().as_posix()
    if not p.startswith("/"):
        p = "/" + p
    return "file://localhost" + urllib.parse.quote(p, safe="/:")


def _sub(parent: ET.Element, tag: str, text: str | int | None = None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if text is not None:
        el.text = str(text)
    return el


def _rate(parent: ET.Element, fps: int = 30) -> None:
    r = _sub(parent, "rate")
    _sub(r, "timebase", fps)
    _sub(r, "ntsc", "FALSE")


def _clip_comment(c: dict) -> str:
    reasons = c.get("reasons") or {}
    parts = [f"#{c.get('rank', '')} ({c.get('kind', '')})"]
    if reasons.get("laugh", 0) >= 0.35:
        parts.append("웃음")
    if reasons.get("excite", 0) >= 0.35:
        parts.append("환호")
    if reasons.get("bgm_warn"):
        parts.append("BGM주의")
    txt = (c.get("text") or "").strip()
    if txt:
        parts.append(txt[:80])
    return " · ".join(parts)


def write_xmeml(
    out_path: Path,
    project: dict,
    candidates: list[dict],
    fps: int = 30,
) -> Path:
    """Premiere Pro / DaVinci Resolve 용 XMEML v5 파일을 작성합니다 (.tmp → 원자적 교체)."""
    src = Path(project["video_path"]).resolve()
    width = int(project.get("width") or 1920)
    height = int(project.get("height") or 1080)
    src_dur_frames = max(1, int(round(float(project.get("duration") or 0) * fps)))
    picked = [c for c in candidates if c.get("picked")]
    if not picked:
        picked = list(candidates)
    picked = sorted(picked, key=lambda c: (0 if c.get("kind") == "short" else 1, float(c.get("start", 0))))

    root = ET.Element("xmeml", {"version": "5"})
    seq = _sub(root, "sequence", None)
    _sub(seq, "name", f"unicut — {project.get('name', '프로젝트')}")
    total_frames = sum(max(1, int(round((float(c["end"]) - float(c["start"])) * fps))) for c in picked)
    _sub(seq, "duration", total_frames)
    _rate(seq, fps)

    tc = _sub(seq, "timecode")
    _rate(tc, fps)
    _sub(tc, "string", "00:00:00:00")
    _sub(tc, "frame", 0)
    _sub(tc, "displayformat", "NDF")

    media = _sub(seq, "media")
    video = _sub(media, "video")
    fmt = _sub(video, "format")
    sc = _sub(fmt, "samplecharacteristics")
    _rate(sc, fps)
    _sub(sc, "width", width)
    _sub(sc, "height", height)
    _sub(sc, "pixelaspectratio", "square")

    vtrack = _sub(video, "track")
    audio = _sub(media, "audio")
    atrack = _sub(audio, "track")

    file_id = "unicut-source-1"
    file_url = _file_url(src)
    cursor = 0

    for idx, c in enumerate(picked, 1):
        in_f = max(0, int(round(float(c["start"]) * fps)))
        out_f = min(src_dur_frames, max(in_f + 1, int(round(float(c["end"]) * fps))))
        length = out_f - in_f
        end_cursor = cursor + length
        label = f"{'쇼츠' if c.get('kind') == 'short' else '하이라이트'}_{idx:02d}"
        comment = _clip_comment(c)

        # 비디오 클립
        vclip = _sub(vtrack, "clipitem", None)
        vclip.set("id", f"vclip-{idx}")
        _sub(vclip, "name", label)
        _sub(vclip, "enabled", "TRUE")
        _sub(vclip, "duration", src_dur_frames)
        _rate(vclip, fps)
        _sub(vclip, "start", cursor)
        _sub(vclip, "end", end_cursor)
        _sub(vclip, "in", in_f)
        _sub(vclip, "out", out_f)

        f_el = _sub(vclip, "file", None)
        f_el.set("id", file_id)
        if idx == 1:
            _sub(f_el, "name", src.name)
            _sub(f_el, "pathurl", file_url)
            _rate(f_el, fps)
            _sub(f_el, "duration", src_dur_frames)
            fmedia = _sub(f_el, "media")
            fv = _sub(fmedia, "video")
            fvs = _sub(fv, "samplecharacteristics")
            _rate(fvs, fps)
            _sub(fvs, "width", width)
            _sub(fvs, "height", height)
            fa = _sub(fmedia, "audio")
            fas = _sub(fa, "samplecharacteristics")
            _sub(fas, "depth", 16)
            _sub(fas, "samplerate", 48000)

        mk = _sub(vclip, "marker")
        _sub(mk, "name", label)
        _sub(mk, "comment", comment)
        _sub(mk, "in", in_f)
        _sub(mk, "out", -1)

        # 오디오 클립 (비디오와 동일 구간 링크)
        aclip = _sub(atrack, "clipitem", None)
        aclip.set("id", f"aclip-{idx}")
        _sub(aclip, "name", label)
        _sub(aclip, "enabled", "TRUE")
        _sub(aclip, "duration", src_dur_frames)
        _rate(aclip, fps)
        _sub(aclip, "start", cursor)
        _sub(aclip, "end", end_cursor)
        _sub(aclip, "in", in_f)
        _sub(aclip, "out", out_f)
        af = _sub(aclip, "file", None)
        af.set("id", file_id)

        # 시퀀스 마커도 함께 기록 (타임라인에서 한눈에 구간 확인)
        smk = _sub(seq, "marker")
        _sub(smk, "name", label)
        _sub(smk, "comment", comment)
        _sub(smk, "in", cursor)
        _sub(smk, "out", -1)

        cursor = end_cursor

    ET.indent(root, space="  ")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".xml.tmp")
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="unicode")
    tmp.write_text(xml_text, encoding="utf-8")
    tmp.replace(out_path)
    return out_path
