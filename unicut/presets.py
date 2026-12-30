"""편집 스타일 프리셋 저장 · 불러오기 · JSON 파일 공유 (.unicut-preset.json).

유저가 맞춘 쇼츠 연출 설정(자막 스타일·무료 폰트·레이아웃·색보정·제목 띠·훅·점프컷·줌인·효과음·BGM)을
이름 붙여 저장하거나 JSON 파일 하나로 다른 스트리머·편집자와 공유할 수 있습니다.
"""
from __future__ import annotations

import re

from . import db

SETTING_KEY = "style_presets"

BUILTIN_PRESETS = [
    {
        "id": "builtin_dopamine_shorts",
        "name": "도파민 쇼츠 정석 (꽉 찬 세로 · 자동 공백컷 · 줌인 · 추천)",
        "builtin": True,
        "options": {
            "short_style": "variety",
            "short_font": "blackhansans",
            "short_layout": "crop",
            "short_color": "warm",
            "short_title_bar": True,
            "short_callout": True,
            "short_zoom": True,
            "short_sfx": True,
            "short_hook": False,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
    {
        "id": "builtin_local_reaction",
        "name": "현지 일상 · 반응 쇼츠 (주아체 · 밝은 웜톤 · 친근한 예능)",
        "builtin": True,
        "options": {
            "short_style": "variety",
            "short_font": "jua",
            "short_layout": "crop",
            "short_color": "warm",
            "short_title_bar": True,
            "short_callout": True,
            "short_zoom": False,
            "short_sfx": True,
            "short_hook": False,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
    {
        "id": "builtin_variety_vlog",
        "name": "야방 · 브이로그 풀화면 (흐린 배경 · 풍경 유지)",
        "builtin": True,
        "options": {
            "short_style": "variety",
            "short_font": "blackhansans",
            "short_layout": "blur",
            "short_color": "warm",
            "short_title_bar": True,
            "short_callout": True,
            "short_zoom": True,
            "short_sfx": True,
            "short_hook": False,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
    {
        "id": "builtin_dopamine_pop",
        "name": "도파민 숏폼 (빠른 템포 · 훅 · 점프컷)",
        "builtin": True,
        "options": {
            "short_style": "pop",
            "short_font": "dohyeon",
            "short_layout": "crop",
            "short_color": "warm",
            "short_title_bar": True,
            "short_callout": True,
            "short_zoom": True,
            "short_sfx": True,
            "short_hook": True,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
    {
        "id": "builtin_night_vlog",
        "name": "감성 밤거리 브이로그",
        "builtin": True,
        "options": {
            "short_style": "vlog",
            "short_font": "jua",
            "short_layout": "blur",
            "short_color": "night",
            "short_title_bar": True,
            "short_callout": False,
            "short_zoom": False,
            "short_sfx": False,
            "short_hook": False,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
    {
        "id": "builtin_split_reaction",
        "name": "리액션 2분할 (위 얼굴 + 아래 전체)",
        "builtin": True,
        "options": {
            "short_style": "variety",
            "short_font": "blackhansans",
            "short_layout": "split",
            "short_color": "warm",
            "short_title_bar": True,
            "short_callout": True,
            "short_zoom": True,
            "short_sfx": True,
            "short_hook": True,
            "short_jumpcut": True,
            "short_bgm_id": "",
        },
    },
]

ALLOWED_KEYS = {
    "short_style", "short_font", "short_layout", "short_color",
    "short_title_bar", "short_callout", "short_zoom", "short_sfx",
    "short_hook", "short_jumpcut", "short_bgm_id",
}


def _clean_options(opts: dict | None) -> dict:
    out = {}
    for k, v in (opts or {}).items():
        if k in ALLOWED_KEYS:
            out[k] = v
    return out


def list_all() -> list[dict]:
    custom = db.get_setting(SETTING_KEY, []) or []
    return list(BUILTIN_PRESETS) + [p for p in custom if isinstance(p, dict) and p.get("id")]


def save_custom(name: str, options: dict) -> dict:
    title = (name or "").strip()[:40]
    if not title:
        raise ValueError("프리셋 이름을 적어주세요.")
    slug = re.sub(r"[^0-9a-zA-Z가-힣_-]+", "_", title).strip("_") or "custom"
    pid = f"user_{slug}"
    custom = [p for p in (db.get_setting(SETTING_KEY, []) or []) if isinstance(p, dict) and p.get("id") != pid]
    item = {"id": pid, "name": title, "builtin": False, "options": _clean_options(options)}
    custom.append(item)
    db.set_setting(SETTING_KEY, custom)
    return item


def delete_custom(pid: str) -> list[dict]:
    custom = [p for p in (db.get_setting(SETTING_KEY, []) or []) if isinstance(p, dict) and p.get("id") != pid]
    db.set_setting(SETTING_KEY, custom)
    return list_all()
