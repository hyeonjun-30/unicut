"""무료 상업용 에셋 허브 — 한글 자막 폰트(SIL OFL) · 효과음(SFX 10종) · 배경음(BGM 4종).

원칙
  - 모든 에셋은 상업적 유튜브 수익 창출이 가능한 무료 라이선스(SIL OFL / CC0 자체 합성)만 사용합니다.
  - 설치 파일(.exe)을 가볍게 유지하기 위해 폰트는 선택 시 data/assets/fonts/ 에 1회만 내려받습니다.
  - 오프라인이거나 받기에 실패하면 윈도우 기본 폰트(Malgun Gothic)로 안전하게 폴백합니다.
"""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path

from . import sfx
from .aspects import log
from .paths import DATA_DIR

FONT_DIR = DATA_DIR / "assets" / "fonts"
DEFAULT_SYS_FONT = "Malgun Gothic" if os.name == "nt" else "Noto Sans CJK KR"

FONT_CATALOG = [
    {
        "id": "system",
        "name": "기본 고딕 (맑은 고딕 · 설치 불필요)",
        "family": DEFAULT_SYS_FONT,
        "file": None,
        "url": None,
        "license": "OS 기본 내장",
    },
    {
        "id": "blackhansans",
        "name": "검은고딕 (예능 · 제목 띠 추천)",
        "family": "Black Han Sans",
        "file": "BlackHanSans-Regular.ttf",
        "url": "https://github.com/google/fonts/raw/main/ofl/blackhansans/BlackHanSans-Regular.ttf",
        "license": "SIL OFL 1.1 (Google Fonts · 상업 가능)",
    },
    {
        "id": "jua",
        "name": "주아체 (친근한 브이로그 · 토크)",
        "family": "Jua",
        "file": "Jua-Regular.ttf",
        "url": "https://github.com/google/fonts/raw/main/ofl/jua/Jua-Regular.ttf",
        "license": "SIL OFL 1.1 (Google Fonts · 상업 가능)",
    },
    {
        "id": "dohyeon",
        "name": "도현체 (임팩트 · 강조 자막)",
        "family": "Do Hyeon",
        "file": "DoHyeon-Regular.ttf",
        "url": "https://github.com/google/fonts/raw/main/ofl/dohyeon/DoHyeon-Regular.ttf",
        "license": "SIL OFL 1.1 (Google Fonts · 상업 가능)",
    },
    {
        "id": "notosanskr",
        "name": "Noto Sans KR (깔끔한 기본 고딕)",
        "family": "Noto Sans KR",
        "file": "NotoSansKR.ttf",
        "url": "https://github.com/google/fonts/raw/main/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf",
        "license": "SIL OFL 1.1 (Google Fonts · 상업 가능)",
    },
]


def _font_entry(font_id: str) -> dict:
    for f in FONT_CATALOG:
        if f["id"] == font_id:
            return f
    return FONT_CATALOG[0]


def ensure_font(font_id: str, auto_download: bool = True) -> tuple[str, Path | None]:
    """폰트 ID → (ASS 에 넣을 Fontname, .ttf 파일 경로 또는 None)."""
    entry = _font_entry(font_id)
    if not entry["file"] or not entry["url"]:
        return entry["family"], None
    p = FONT_DIR / entry["file"]
    if p.is_file() and p.stat().st_size > 10_000:
        return entry["family"], p
    if not auto_download or os.environ.get("UNICUT_OFFLINE"):
        return DEFAULT_SYS_FONT, None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".ttf.tmp")
        log.info("무료 폰트 받는 중 (%s): %s", entry["family"], entry["url"])
        req = urllib.request.Request(entry["url"], headers={"User-Agent": "unicut-assets"})
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
            while True:
                buf = r.read(1 << 16)
                if not buf:
                    break
                f.write(buf)
        if tmp.stat().st_size < 10_000:
            tmp.unlink(missing_ok=True)
            return DEFAULT_SYS_FONT, None
        tmp.replace(p)
        log.info("무료 폰트 준비 완료: %s", p)
        return entry["family"], p
    except Exception as e:
        log.info("무료 폰트 받기 실패 (기본 폰트로 대체): %s", e)
        return DEFAULT_SYS_FONT, None


def catalog() -> dict:
    fonts = []
    for f in FONT_CATALOG:
        installed = (f["file"] is None) or (FONT_DIR / f["file"]).is_file()
        fonts.append({
            "id": f["id"],
            "name": f["name"],
            "family": f["family"],
            "license": f["license"],
            "installed": installed,
        })
    return {
        "fonts": fonts,
        "sfx": list(sfx.SFX_CATALOG),
        "bgm": list(sfx.BGM_CATALOG),
    }
