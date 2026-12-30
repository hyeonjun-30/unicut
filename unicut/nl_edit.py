"""말로 시키는 AI 편집 명령 파서 (03 FFmpeg Skill · 04 Claude FFmpeg 컨셉).

명령어를 몰라도 한국어 한 줄로 배속 · 앞뒤 자르기 · 길거리 잡음 제거 · 밝기/선명도 ·
NG/필러 자동 삭제 · 슬라이드 장소 배너(로워서드) · 구독 아웃트로 모션을 한 번에 적용합니다.
"""
from __future__ import annotations

import re


def parse_edit_command(command: str, cand: dict) -> tuple[dict, list[str]]:
    """한국어 편집 지시문 → (후보에 반영할 변경 딕셔너리, 적용 요약 리스트).

    반환 changes 에는 start, end, title, edit_ops 중 변경된 키만 들어갑니다.
    """
    txt = (command or "").strip()
    if not txt:
        return {}, []

    ops = dict(cand.get("edit_ops") or {})
    ops.setdefault("cuts", [])
    ops.setdefault("speed", 1.0)
    ops.setdefault("sfx", [])

    start = float(cand.get("start", 0.0))
    end = float(cand.get("end", start + 15.0))
    changes: dict = {}
    notes: list[str] = []

    # 1) 배속 ("1.2배속", "1.15x", "빠르게", "느리게", "원래 속도")
    m_spd = re.search(r"(\d+(?:\.\d+)?)\s*(?:배속|배|x)\b", txt, re.I)
    if m_spd:
        sp = max(0.75, min(2.0, round(float(m_spd.group(1)), 2)))
        ops["speed"] = sp
        notes.append(f"배속 {sp}x")
    elif any(k in txt for k in ("원래 속도", "정배속", "보통 속도")):
        ops["speed"] = 1.0
        notes.append("배속 1.0x")
    elif any(k in txt for k in ("빠르게", "템포 올", "속도 올")):
        ops["speed"] = 1.15
        notes.append("배속 1.15x")
    elif any(k in txt for k in ("느리게", "천천히")):
        ops["speed"] = 0.9
        notes.append("배속 0.9x")

    # 2) 앞/뒤 자르기 ("앞 2초 잘라", "앞에서 3.5초 컷", "뒤 2초 빼")
    m_front = re.search(r"앞(?:에서)?\s*(\d+(?:\.\d+)?)\s*초", txt)
    if m_front:
        cut_s = float(m_front.group(1))
        if end - (start + cut_s) >= 3.0:
            start = round(start + cut_s, 2)
            changes["start"] = start
            notes.append(f"앞 {cut_s:g}초 자름")

    m_back = re.search(r"뒤(?:에서)?\s*(\d+(?:\.\d+)?)\s*초", txt)
    if m_back:
        cut_e = float(m_back.group(1))
        if (end - cut_e) - start >= 3.0:
            end = round(end - cut_e, 2)
            changes["end"] = end
            notes.append(f"뒤 {cut_e:g}초 자름")

    # 3) 길거리 잡음/노이즈 제거 (highpass + afftdn)
    if any(k in txt for k in ("잡음 끄", "노이즈 끄", "잡음 해제")):
        ops["denoise"] = False
        notes.append("잡음 제거 끔")
    elif any(k in txt for k in ("잡음", "노이즈", "소음 제거", "오토바이", "목소리 선명", "클린 오디오")):
        ops["denoise"] = True
        notes.append("길거리 잡음 제거 ON")

    # 4) 화면 밝기 · 선명도
    if any(k in txt for k in ("밝게", "환하게", "어두운 화면")):
        ops["bright"] = 0.08
        notes.append("화면 밝게 보정")
    elif any(k in txt for k in ("어둡게", "차분하게")):
        ops["bright"] = -0.06
        notes.append("화면 차분하게 보정")
    if any(k in txt for k in ("선명하게", "또렷하게", "샤픈")):
        ops["sharpen"] = True
        notes.append("화질 선명화 ON")

    # 5) Ghost Editor 식 NG 컷 · 말더듬 · 필러 자동 삭제
    if any(k in txt for k in ("ng 끄", "필러 끄")):
        ops["ng_cut"] = False
        notes.append("NG/필러 삭제 끔")
    elif any(k in txt.lower() for k in ("ng", "말더듬", "필러", "버벅", "헛소리")):
        ops["ng_cut"] = True
        notes.append("NG·말더듬 자동 삭제 ON")

    # 6) 슬라이드 장소/화자 모션 배너 (로워서드)
    m_lt = re.search(r"(?:배너|로워서드|장소|이름표)\s*['\"「]([^'\"」]{1,28})['\"」]", txt)
    if m_lt:
        ops["lower_third"] = m_lt.group(1).strip()
        notes.append(f"모션 배너 '{ops['lower_third']}'")
    elif any(k in txt for k in ("배너 없", "배너 삭제", "로워서드 없")):
        ops["lower_third"] = ""
        notes.append("모션 배너 제거")

    # 7) 구독/좋아요 아웃트로 모션 카드
    if any(k in txt for k in ("아웃트로 없", "아웃트로 끄")):
        ops["outro"] = False
        notes.append("구독 아웃트로 끔")
    elif any(k in txt for k in ("아웃트로", "구독 카드", "구독 배너", "좋아요 카드")):
        ops["outro"] = True
        notes.append("구독 아웃트로 모션 ON")

    # 8) 상단 제목 변경 ("제목 '베트남 충격 반전'")
    m_tt = re.search(r"제목\s*['\"「]([^'\"」]{2,36})['\"」]", txt)
    if m_tt:
        changes["title"] = m_tt.group(1).strip()
        notes.append(f"제목 '{changes['title']}'")

    if notes:
        changes["edit_ops"] = ops
    return changes, notes
