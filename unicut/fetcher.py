"""주소로 다시보기 받기 — 킥 · 숲.

직접 킥·숲 API 를 부르지 않고 yt-dlp 를 씁니다.
  - 킥은 영상 주소를 주는 방식이 자주 바뀝니다 (최근에도 web.kick.com 의 다른 주소로 바뀜).
    yt-dlp 는 수많은 사람이 쓰면서 바로바로 고쳐지기 때문에, 사이트가 바뀌어도
    "받기 기능 업데이트" 버튼 하나로 따라갈 수 있습니다.
  - 킥은 봇 차단(Cloudflare)이 있어서 브라우저 흉내(curl_cffi)가 필요합니다. 설치하기.bat 이 같이 넣습니다.

받을 수 있는 주소
  킥  영상   https://kick.com/<채널>/videos/<번호>
  킥  목록   https://kick.com/<채널>/videos            (또는 채널 이름만)
  숲  영상   https://vod.sooplive.com/player/<번호>
  숲  목록   https://www.sooplive.com/station/<아이디>   (/vod 는 알아서 붙임)

채팅은 받지 않습니다 — 두 사이트 모두 다시보기 채팅을 공개적으로 주는 방법이 확인되지 않았습니다.
(우니우니가 방송 중에 채팅 시각을 모아두는 방식을 따로 준비합니다. 설계.md 참고)
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from .aspects import Cancelled, UnicutError, log
from .hardware import NO_WINDOW, ffmpeg_path
from .media import run_ffmpeg

KICK_VOD = re.compile(r"https?://(?:www\.)?kick\.com/([\w-]+)/videos/([\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})", re.I)
KICK_LIST = re.compile(r"https?://(?:www\.)?kick\.com/([\w-]+)(?:/videos)?/?(?:[?#].*)?$", re.I)
SOOP_VOD = re.compile(r"https?://vod\.sooplive\.(?:com|co\.kr)/(?:player|PLAYER/STATION)/(\d+)", re.I)
SOOP_LIST = re.compile(r"https?://(?:www\.|ch\.|play\.)?sooplive\.(?:com|co\.kr)/(?:station/)?([\w-]+)(?:/vod)?/?(?:[?#].*)?$", re.I)
YOUTUBE_VOD = re.compile(r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/)|youtu\.be/)([\w-]{6,})", re.I)


def classify(text: str) -> tuple[str, str]:
    """(종류, 다듬은 주소). 종류: kick_vod / soop_vod / youtube_vod / kick_list / soop_list"""
    u = (text or "").strip()
    if m := KICK_VOD.match(u):
        return "kick_vod", f"https://kick.com/{m.group(1)}/videos/{m.group(2).lower()}"
    if m := SOOP_VOD.match(u):
        return "soop_vod", f"https://vod.sooplive.com/player/{m.group(1)}"
    if m := YOUTUBE_VOD.match(u):
        return "youtube_vod", f"https://www.youtube.com/watch?v={m.group(1)}"
    if m := KICK_LIST.match(u):
        return "kick_list", f"https://kick.com/{m.group(1)}/videos"
    if m := SOOP_LIST.match(u):
        if m.group(1).lower() in ("player", "station"):
            raise UnicutError("숲 주소를 알아보지 못했습니다.", "다시보기 주소(vod.sooplive.com/player/번호) 또는 방송국 주소를 넣어주세요.")
        return "soop_list", f"https://www.sooplive.com/station/{m.group(1)}/vod"
    raise UnicutError("킥·숲·유튜브 주소가 아닙니다.",
                      "예) https://kick.com/채널/videos/번호  ·  https://vod.sooplive.com/player/번호  ·  https://youtu.be/영상ID")


def channel_url(platform: str, channel: str) -> str:
    ch = re.sub(r"[^\w-]", "", (channel or "").strip().split("/")[-1])
    if not ch:
        raise UnicutError("채널 이름을 적어주세요.")
    return f"https://kick.com/{ch}/videos" if platform == "kick" else f"https://www.sooplive.com/station/{ch}/vod"


def _ydl():
    try:
        import yt_dlp
    except ImportError:
        raise UnicutError("받기 모듈(yt-dlp)이 설치되지 않았습니다.", "설치하기.bat 을 다시 실행해주세요.")
    return yt_dlp


class _Log:
    """yt-dlp 의 영어 메시지는 로그 파일로만 보냅니다."""

    def debug(self, msg):
        if not msg.startswith("[debug]"):
            log.info("yt-dlp %s", msg)

    def info(self, msg):
        log.info("yt-dlp %s", msg)

    def warning(self, msg):
        log.info("yt-dlp 경고 %s", msg)

    def error(self, msg):
        log.error("yt-dlp %s", msg)


def explain(e: Exception) -> UnicutError:
    """yt-dlp 오류를 사람이 할 수 있는 일로."""
    m = str(e)
    low = m.lower()
    if "sub_only" in low or "subscriber" in low:
        return UnicutError("구독자 전용 다시보기라 받을 수 없습니다.", "공개 다시보기만 받을 수 있습니다.")
    if "private" in low or "로그인" in m or "login" in low or "age" in low and "restrict" in low:
        return UnicutError("비공개이거나 로그인이 필요한 다시보기입니다.", "공개로 바꾼 뒤 다시 해주세요.")
    if "404" in low or "not found" in low or "does not exist" in low:
        return UnicutError("다시보기를 찾지 못했습니다.", "주소가 맞는지, 지워지지 않았는지 확인해주세요. (킥은 30일쯤 지나면 지웁니다)")
    if "403" in low or "cloudflare" in low or "impersonat" in low:
        return UnicutError("사이트가 받기를 막았습니다.", "이 PC 사양 → '받기 기능 업데이트' 를 누른 뒤 다시 해보세요.")
    if "timed out" in low or "connection" in low or "network" in low or "resolve" in low:
        return UnicutError("인터넷 연결이 끊겼습니다.", "연결을 확인하고 '다시 하기' 를 누르면 받던 곳부터 이어서 받습니다.")
    if "no space" in low:
        return UnicutError("디스크 공간이 부족합니다.", "받은영상 폴더가 있는 드라이브를 비워주세요. 3시간 방송은 5~10GB 쯤 됩니다.")
    return UnicutError(f"다시보기를 받지 못했습니다: {m[:200]}", "이 PC 사양 → '받기 기능 업데이트' 를 누른 뒤 다시 해보세요.")


def started_at(info: dict) -> str | None:
    """방송 시작 시각 (이 PC 의 시간대). 채팅·후원 기록을 영상에 맞출 때 씁니다."""
    for k in ("release_timestamp", "timestamp"):
        v = info.get(k)
        if isinstance(v, (int, float)) and v > 1e9:
            return datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")
    return None


def _list_soop_channel(station: str, limit: int = 20) -> list[dict]:
    """SOOP 방송국 공개 다시보기 API 로 최신 VOD 목록(제목·조회수·길이·썸네일)을 0.3초 만에 조회합니다."""
    import json
    import urllib.request

    url = f"https://chapi.sooplive.co.kr/api/{station}/vods/review?per_page={max(10, limit)}&page=1&orderby=reg_date"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.sooplive.com/"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = []
    for it in (data.get("data") or [])[:limit]:
        tno = it.get("title_no")
        if not tno:
            continue
        ucc = it.get("ucc") or {}
        dur_ms = int(ucc.get("total_file_duration") or 0)
        thumb = str(ucc.get("thumb") or "")
        if thumb.startswith("//"):
            thumb = "https:" + thumb
        views = int((it.get("count") or {}).get("read_cnt") or 0)
        reg = str(it.get("reg_date") or "").replace("T", " ")[:19] or None
        out.append({
            "url": f"https://vod.sooplive.com/player/{tno}",
            "title": str(it.get("title_name") or "제목 없음"),
            "duration": round(dur_ms / 1000.0) if dur_ms > 0 else None,
            "started_at": reg,
            "thumbnail": thumb or None,
            "views": views,
        })
    return out


def list_channel(url: str, limit: int = 12) -> list[dict]:
    """채널의 최근 다시보기 목록 (받지는 않음)."""
    kind, clean_url = classify(url)
    if kind == "soop_list":
        m = SOOP_LIST.match(clean_url)
        if m:
            try:
                items = _list_soop_channel(m.group(1), limit=max(limit, 20))
                if items:
                    return items[:limit]
            except Exception as e:
                log.info("SOOP 공개 목록 API 건너뜀 (yt-dlp 폴백): %s", e)

    yt_dlp = _ydl()
    opts = with_impersonate(yt_dlp, {"quiet": True, "skip_download": True, "extract_flat": "in_playlist",
                                     "playlistend": limit, "logger": _Log(), "noprogress": True})
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(clean_url, download=False)
    except Exception as e:
        raise explain(e)
    out = []
    for en in (info or {}).get("entries") or []:
        if not en:
            continue
        u = en.get("url") or en.get("webpage_url") or ""
        try:
            k2, u = classify(u)
        except UnicutError:
            continue
        if k2 not in ("kick_vod", "soop_vod", "youtube_vod"):
            continue
        out.append({"url": u, "title": en.get("title") or "제목 없음", "duration": en.get("duration"),
                    "started_at": started_at(en), "thumbnail": en.get("thumbnail"),
                    "views": int(en.get("view_count") or 0)})
    return out


def _impersonate(yt_dlp):
    """브라우저 흉내 — curl_cffi 가 있으면 켭니다 (킥은 이게 없으면 막힐 때가 많음)."""
    import importlib.util
    if importlib.util.find_spec("curl_cffi") is None:
        return None
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget
        return ImpersonateTarget.from_str("chrome")
    except Exception:
        return None


def with_impersonate(yt_dlp, opts: dict) -> dict:
    t = _impersonate(yt_dlp)
    if t is not None:
        opts["impersonate"] = t
    return opts


def safe_stem(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s or "").strip(" .")
    return re.sub(r"\s+", " ", s)[:80] or "다시보기"


def download(url: str, out_dir: Path, on_progress: Callable[[float], None], should_stop: Callable[[], bool]) -> dict:
    """받아서 mp4 하나로. 여러 조각(숲의 1부·2부 등)이면 순서대로 이어 붙입니다.
    중간에 끊기면 다음에 받던 곳부터 이어서 받습니다(.part 파일)."""
    yt_dlp = _ydl()
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_path()  # 없으면 여기서 바로 알림

    if free_gb(out_dir) < 3:
        raise UnicutError(f"받을 곳({out_dir}) 의 남은 공간이 3GB 보다 적습니다.",
                          "3시간 방송은 5~10GB 쯤 됩니다. 공간을 비우거나, 설정에서 받을 위치를 다른 드라이브로 바꿔주세요.")
    probe_opts = with_impersonate(yt_dlp, {"quiet": True, "skip_download": True, "logger": _Log(), "noprogress": True})
    try:
        with yt_dlp.YoutubeDL(probe_opts) as y:
            info = y.extract_info(url, download=False)
    except Exception as e:
        raise explain(e)
    if info.get("is_live") or info.get("live_status") == "is_live":
        raise UnicutError("아직 방송 중인 다시보기입니다.", "방송이 끝나고 다시보기가 다 만들어진 뒤에 받아주세요.")

    entries = [e for e in (info.get("entries") or [info]) if e]
    title = info.get("title") or (entries[0].get("title") if entries else "") or "다시보기"
    stem = safe_stem(f"{title} {info.get('id', '')}".strip())
    final = out_dir / f"{stem}.mp4"
    meta = {"title": title, "started_at": started_at(info) or (started_at(entries[0]) if entries else None),
            "path": str(final), "parts": len(entries)}
    if final.exists() and final.stat().st_size > 0:
        log.info("이미 받은 영상: %s", final)
        return meta

    total_parts = len(entries)
    state = {"part": 0}

    def hook(d):
        if should_stop():
            raise yt_dlp.utils.DownloadCancelled()
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate")
            frac = (d.get("downloaded_bytes", 0) / tot) if tot else 0
            if not tot and d.get("fragment_count"):
                frac = (d.get("fragment_index") or 0) / d["fragment_count"]
            on_progress(min(0.99, (state["part"] + frac) / total_parts))

    parts: list[Path] = []
    for i, en in enumerate(entries):
        state["part"] = i
        target = out_dir / (f"{stem}.part{i + 1}" if total_parts > 1 else stem)
        opts = {
            "format": "bv*+ba/b", "merge_output_format": "mp4", "outtmpl": str(target) + ".%(ext)s",
            "continuedl": True, "concurrent_fragment_downloads": 4, "retries": 10, "fragment_retries": 10,
            "progress_hooks": [hook], "logger": _Log(), "noprogress": True, "quiet": True,
            "ffmpeg_location": str(Path(ffmpeg_path()).parent),
        }
        opts = with_impersonate(yt_dlp, opts)
        # SOOP 멀티파트 VOD 는 모든 파트의 webpage_url 이 같아 재추출 시 1부만 N번 반복될 수 있습니다.
        # 이미 추출된 파트(url 또는 formats 보유)는 process_ie_result 로 직접 받아 중복·재요청을 원천 차단합니다.
        has_direct = bool(en.get("url") or en.get("formats"))
        src = en.get("webpage_url") or en.get("url") or url
        if total_parts > 1 and not has_direct:
            src = url
            opts["playlist_items"] = str(i + 1)
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                if total_parts > 1 and has_direct:
                    got = y.process_ie_result(dict(en), download=True)
                else:
                    got = y.extract_info(src, download=True)
                p = Path(y.prepare_filename(got)).with_suffix(".mp4")
                if not p.exists():
                    p = next(iter(sorted(out_dir.glob(target.name + ".*"))), p)
        except yt_dlp.utils.DownloadCancelled:
            raise Cancelled()
        except Cancelled:
            raise
        except Exception as e:
            raise explain(e)
        parts.append(p)

    if len(parts) == 1:
        parts[0].replace(final)
    else:
        lst = out_dir / f"{stem}.concat.txt"
        lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(final)],
                   float(info.get("duration") or 0), None, should_stop, what="조각 이어 붙이기")
        lst.unlink(missing_ok=True)
        for p in parts:
            p.unlink(missing_ok=True)
    on_progress(1.0)
    return meta


def update_downloader() -> str:
    """사이트가 바뀌어서 받기가 안 될 때 — yt-dlp 를 최신으로."""
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "yt-dlp[default,curl-cffi]"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                       timeout=600)
    if r.returncode != 0:
        raise UnicutError("받기 기능을 업데이트하지 못했습니다.", (r.stderr or r.stdout)[-300:])
    try:
        out = subprocess.run([sys.executable, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"],
                             capture_output=True, text=True, creationflags=NO_WINDOW, timeout=60).stdout.strip()
    except Exception:
        out = ""
    return out or "최신"


def version() -> str:
    try:
        import yt_dlp
        return yt_dlp.version.__version__
    except Exception:
        return ""


def free_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / 1024 ** 3
    except OSError:
        return 0.0


# ---------- 킥(Kick) 채팅 자동 탐지 · 수집 ----------
_UUID_RE = re.compile(r"([\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})", re.I)


def extract_kick_uuid(text: str | None) -> str | None:
    """킥 다시보기 URL 또는 파일명([uuid].mp4 등)에서 VOD UUID 를 추출합니다."""
    if not text:
        return None
    m = _UUID_RE.search(str(text))
    return m.group(1).lower() if m else None


def find_companion_chat(video_path: str | None) -> str | None:
    """영상 파일 옆(또는 형제 채팅 폴더)에 같이 저장된 킥·숲 채팅 파일을 자동으로 찾습니다."""
    if not video_path:
        return None
    vp = Path(video_path)
    if not vp.exists():
        return None
    uuid = extract_kick_uuid(vp.name)
    stem = vp.stem
    exts = (".json", ".jsonl", ".csv", ".txt")
    dirs = [vp.parent]
    for sub in ("채팅", "chat", "chats", "Chat"):
        for base in (vp.parent, vp.parent.parent):
            cand_dir = base / sub
            if cand_dir.is_dir():
                dirs.append(cand_dir)
    for d in dirs:
        try:
            for f in d.iterdir():
                if not f.is_file() or f.suffix.lower() not in exts:
                    continue
                if uuid and uuid in f.name.lower():
                    return str(f)
                if len(stem) >= 10 and f.stem.startswith(stem[:24]) and f != vp:
                    return str(f)
        except OSError:
            continue
    return None


def fetch_kick_chat(uuid_or_url: str, out_path: Path, should_stop: Callable[[], bool] | None = None,
                    max_steps: int = 120) -> Path | None:
    """킥 공개 VOD API 에서 채팅 타임스탬프를 자동 수집해 JSON 으로 저장합니다.

    Cloudflare 차단·오프라인·만료 VOD 등으로 실패해도 None 만 돌려주어 분석을 멈추지 않습니다.
    """
    import json
    import os
    from datetime import timedelta, timezone

    if os.environ.get("UNICUT_OFFLINE"):
        return None
    uuid = extract_kick_uuid(uuid_or_url)
    if not uuid:
        return None
    try:
        from curl_cffi import requests as c_req
    except Exception:
        return None

    try:
        r = c_req.get(f"https://kick.com/api/v1/video/{uuid}", impersonate="chrome", timeout=12)
        if r.status_code != 200:
            log.info("킥 VOD 정보 조회 실패 (%s): HTTP %s", uuid, r.status_code)
            return None
        vinfo = r.json()
        ls = vinfo.get("livestream") or {}
        ch_id = ls.get("channel_id") or (ls.get("channel") or {}).get("id")
        raw_start = ls.get("start_time") or ls.get("created_at") or vinfo.get("created_at")
        dur_ms = int(ls.get("duration") or vinfo.get("duration") or 0)
        if not ch_id or not raw_start:
            return None
        start_str = str(raw_start).replace(" ", "T")
        if not start_str.endswith("Z") and "+" not in start_str:
            start_str += "+00:00"
        start_dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        dur_sec = max(60.0, dur_ms / 1000.0 if dur_ms > 100000 else float(dur_ms or 3600))

        # 방송 전체 길이에 맞춰 균일 간격(최소 30초 ~ 최대 5분)으로 채팅 밀도 스냅샷 수집
        step_sec = max(30.0, dur_sec / max(1, max_steps))
        seen_ids: set[str] = set()
        msgs: list[dict] = []
        cur = 0.0
        while cur < dur_sec:
            if should_stop and should_stop():
                raise Cancelled()
            t_iso = (start_dt + timedelta(seconds=cur)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            resp = c_req.get(
                f"https://kick.com/api/v2/channels/{ch_id}/messages",
                params={"start_time": t_iso},
                impersonate="chrome",
                timeout=10,
            )
            if resp.status_code == 200:
                data = (resp.json().get("data") or {}).get("messages") or []
                for m in data:
                    mid = str(m.get("id") or "")
                    if mid and mid in seen_ids:
                        continue
                    if mid:
                        seen_ids.add(mid)
                    ca = m.get("created_at")
                    if not ca:
                        continue
                    try:
                        mdt = datetime.fromisoformat(str(ca).replace("Z", "+00:00"))
                        if mdt.tzinfo is None:
                            mdt = mdt.replace(tzinfo=timezone.utc)
                        off = (mdt - start_dt).total_seconds()
                        if 0 <= off <= dur_sec:
                            msgs.append({"offset": round(off, 2), "text": str(m.get("content") or "")[:120]})
                    except ValueError:
                        continue
            elif resp.status_code in (403, 429):
                break
            cur += step_sec

        if len(msgs) < 5:
            log.info("킥 채팅 수집 결과 부족 (%d건) — 건너뜀", len(msgs))
            return None
        msgs.sort(key=lambda x: x["offset"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
        log.info("킥 채팅 자동 수집 완료: %d건 → %s", len(msgs), out_path.name)
        return out_path
    except Cancelled:
        raise
    except Exception as e:
        log.info("킥 채팅 자동 수집 건너뜀: %s", e)
        return None

