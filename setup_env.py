"""unicut 첫 실행 준비 — 데스크톱 앱(src-tauri)이 설치 폴더 안의 파이썬으로 부릅니다.

    python setup_env.py --home <데이터 폴더> --app <unicut 코드 폴더>

하는 일 (이미 돼 있으면 건너뜀 — 두 번째부터는 1초 안에 끝남)
  1. python    전용 파이썬 환경 만들기          <home>\\venv
  2. packages  requirements.txt 설치           (음성 인식, 영상 받기, 화면 서버)
  3. gpu       NVIDIA 그래픽카드면 가속 라이브러리 (실패해도 CPU 로 돌아서 멈추지 않음)
  4. ffmpeg    영상 처리 도구 받기               <home>\\ffmpeg\\bin
requirements 가 바뀐 버전으로 업데이트되면 2·3 만 다시 합니다.

진행 상황은 한 줄에 JSON 하나씩 내보냅니다 → 앱이 준비 화면에 그립니다.
  {"step": "packages", "frac": 0.42, "msg": "faster-whisper 받는 중"}
  {"error": "인터넷 연결을 확인해주세요 …"}   ← 이걸 내보내고 끝나면 실패

이 파일은 설치 폴더의 파이썬(표준 라이브러리만)으로 돕니다. 바깥 모듈을 import 하지 않습니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FFMPEG_API = "https://api.github.com/repos/GyanD/codexffmpeg/releases/latest"  # gyan.dev 공식 빌드의 GitHub 배포처
# GTX 10xx(Pascal, compute_cap < 7.5) 는 드라이버가 nvenc 12.2/13.0 한계라 최신 ffmpeg 9.x(13.1 요구)에서 NVENC 가 실패합니다.
FFMPEG_LEGACY_NVENC_URL = "https://github.com/GyanD/codexffmpeg/releases/download/7.0.2/ffmpeg-7.0.2-essentials_build.zip"
UA = {"User-Agent": "unicut-setup", "Accept": "application/vnd.github+json"}

# 단계별 진행률 구간 (전체 0~1 중 어디쯤인지)
SPAN = {"check": (0.0, 0.02), "python": (0.02, 0.08), "packages": (0.08, 0.70), "gpu": (0.70, 0.85), "ffmpeg": (0.85, 0.96)}


def say(step: str, frac: float, msg: str = "") -> None:
    a, b = SPAN.get(step, (0.0, 1.0))
    print(json.dumps({"step": step, "frac": round(a + (b - a) * max(0.0, min(1.0, frac)), 4), "msg": msg}, ensure_ascii=False), flush=True)


def fail(msg: str) -> None:
    print(json.dumps({"error": msg}, ensure_ascii=False), flush=True)
    sys.exit(1)


def venv_python(home: Path) -> Path:
    return home / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def has_nvidia() -> bool:
    if os.environ.get("UNICUT_NO_GPU"):
        return False
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        return r.returncode == 0 and "GPU" in r.stdout
    except Exception:
        return False


def marker_of(app: Path, gpu: bool) -> str:
    h = hashlib.sha256()
    h.update((app / "requirements.txt").read_bytes())
    if gpu and (app / "requirements-nvidia.txt").exists():
        h.update((app / "requirements-nvidia.txt").read_bytes())
    h.update(f"gpu={gpu}".encode())
    return h.hexdigest()


def run_pip(py: Path, args: list[str], step: str, label: str) -> tuple[bool, str]:
    """pip 을 돌리며 'Collecting …' 줄로 진행률을 대충 올립니다 (전체 개수를 미리 알 수 없어서 점점 느리게)."""
    cmd = [str(py), "-m", "pip", "--disable-pip-version-check", "--no-input", "install", "--progress-bar", "off", *args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", creationflags=NO_WINDOW)
    n, tail = 0, []
    for line in p.stdout:  # type: ignore[union-attr]
        line = line.rstrip()
        tail = (tail + [line])[-40:]
        m = re.match(r"\s*(Collecting|Downloading|Installing collected packages)\s*:?\s*(\S*)", line)
        if m:
            n += 1
            name = m.group(2).split("==")[0].split(">=")[0].split("[")[0]
            what = "설치하는 중" if m.group(1).startswith("Installing") else "받는 중"
            say(step, 1 - 0.92 ** n, f"{label} — {name} {what}" if name else f"{label} — {what}")
    code = p.wait()
    return code == 0, "\n".join(tail)


def pip_error(tail: str) -> str:
    low = tail.lower()
    if any(k in low for k in ("connection", "timed out", "temporary failure", "name resolution", "ssl", "proxy", "403")):
        return "인터넷 연결이 안 돼서 모듈을 받지 못했습니다. 연결을 확인하고 '다시 시도' 를 눌러주세요. (회사·학교 망이면 pypi.org 가 막혀 있을 수 있습니다)"
    if "no space" in low:
        return "디스크 공간이 부족합니다. C 드라이브를 2GB 이상 비우고 다시 시도해주세요."
    if "permission" in low or "access is denied" in low:
        return "파일을 쓸 권한이 없습니다. 백신 프로그램이 막고 있는지 확인하고 다시 시도해주세요."
    return "모듈 설치에 실패했습니다. '기록 폴더 열기' 의 setup-error.log 를 보여주세요.\n" + tail[-300:]


def ffmpeg_ready(home: Path) -> bool:
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    if (home / "ffmpeg" / "bin" / exe).exists():
        return True
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def needs_legacy_nvenc() -> bool:
    """GTX 10xx 등 구형 NVIDIA GPU(compute_cap < 7.5)면 NVENC 12.2 호환 ffmpeg(7.0.2)를 씁니다."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "--query-gpu=compute_cap", "--format=csv,noheader"], capture_output=True, text=True,
                           timeout=15, creationflags=NO_WINDOW)
        caps = [float(x.strip()) for x in r.stdout.splitlines() if x.strip() and x.strip() != "[N/A]"]
        return bool(caps) and max(caps) < 7.5
    except Exception:
        return False


def ffmpeg_url() -> str:
    if os.environ.get("UNICUT_FFMPEG_URL"):
        return os.environ["UNICUT_FFMPEG_URL"]
    if needs_legacy_nvenc():
        return FFMPEG_LEGACY_NVENC_URL
    req = urllib.request.Request(FFMPEG_API, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        rel = json.load(r)
    for a in rel.get("assets", []):
        if re.fullmatch(r"ffmpeg-[\d.]+-essentials_build\.zip", a.get("name", "")):
            return a["browser_download_url"]
    raise RuntimeError("ffmpeg 받을 주소를 찾지 못했습니다")


def get_ffmpeg(home: Path) -> None:
    say("ffmpeg", 0.02, "영상 처리 도구(ffmpeg) 주소 확인 중")
    try:
        url = ffmpeg_url()
    except Exception as e:
        fail(f"ffmpeg 를 받을 주소를 찾지 못했습니다 ({e}). 인터넷 연결을 확인하고 다시 시도해주세요.")
    tmp = Path(tempfile.mkdtemp(prefix="unicut-ffmpeg-"))
    zpath = tmp / "ffmpeg.zip"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "unicut-setup"})
        with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got, last = 0, 0.0
            while True:
                buf = r.read(1 << 20)
                if not buf:
                    break
                f.write(buf)
                got += len(buf)
                if time.time() - last > 0.4:
                    last = time.time()
                    frac = got / total if total else 0.5
                    say("ffmpeg", 0.05 + 0.85 * frac, f"ffmpeg 받는 중 — {got // (1 << 20)}MB" + (f" / {total // (1 << 20)}MB" if total else ""))
        say("ffmpeg", 0.92, "ffmpeg 푸는 중")
        dest = home / "ffmpeg" / "bin"
        dest.mkdir(parents=True, exist_ok=True)
        wanted = {"ffmpeg.exe", "ffprobe.exe", "ffmpeg", "ffprobe"}
        found = 0
        with zipfile.ZipFile(zpath) as z:
            for info in z.infolist():
                name = Path(info.filename).name
                if name in wanted and "/bin/" in "/" + info.filename.replace("\\", "/"):
                    with z.open(info) as src, open(dest / name, "wb") as out:
                        shutil.copyfileobj(src, out)
                    if os.name != "nt":
                        (dest / name).chmod(0o755)
                    found += 1
        if found < 2:
            fail("받은 ffmpeg 압축 파일 안에 실행 파일이 없습니다. '다시 시도' 를 눌러주세요.")
    except SystemExit:
        raise
    except Exception as e:
        low = str(e).lower()
        if "no space" in low:
            fail("디스크 공간이 부족해서 ffmpeg 를 받지 못했습니다.")
        fail(f"ffmpeg 를 받지 못했습니다 ({e}). 인터넷 연결을 확인하고 다시 시도해주세요.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--app", required=True)
    a = ap.parse_args()
    home, app = Path(a.home), Path(a.app)
    home.mkdir(parents=True, exist_ok=True)

    say("check", 0.5, "준비된 것 확인하는 중")
    gpu = has_nvidia()
    marker_file = home / "venv" / ".unicut-ready"
    want = marker_of(app, gpu)
    py = venv_python(home)
    modules_ok = py.exists() and marker_file.exists() and marker_file.read_text(encoding="utf-8").strip() == want

    if not modules_ok:
        # 1. 전용 파이썬 환경
        if not py.exists():
            say("python", 0.1, "전용 파이썬 환경 만드는 중")
            r = subprocess.run([sys.executable, "-m", "venv", str(home / "venv")], capture_output=True, text=True,
                               creationflags=NO_WINDOW)
            if r.returncode != 0 or not py.exists():
                fail("전용 파이썬 환경을 만들지 못했습니다. 백신 프로그램이 막고 있는지 확인해주세요.\n" + (r.stderr or "")[-300:])
        say("python", 1.0, "전용 파이썬 환경 준비됨")

        # 2. 모듈
        ok, tail = run_pip(py, ["-r", str(app / "requirements.txt")], "packages", "필요한 모듈")
        if not ok:
            sys.stderr.write(tail)
            fail(pip_error(tail))
        say("packages", 1.0, "모듈 준비됨")

        # 3. 그래픽카드 가속 — 안 돼도 CPU 로 돌아서 멈추지 않습니다
        if gpu and (app / "requirements-nvidia.txt").exists():
            ok, tail = run_pip(py, ["-r", str(app / "requirements-nvidia.txt")], "gpu", "그래픽카드 가속")
            if not ok:
                sys.stderr.write(tail)
                say("gpu", 1.0, "그래픽카드 가속을 받지 못해서 음성 인식은 CPU 로 돕니다")
                want = marker_of(app, False)  # 다음에 다시 시도하게 표시를 남기지 않음
            else:
                say("gpu", 1.0, "그래픽카드 가속 준비됨")
        else:
            say("gpu", 1.0, "NVIDIA 그래픽카드가 없어서 건너뜀")
        marker_file.write_text(want, encoding="utf-8")

    # 4. ffmpeg
    if not ffmpeg_ready(home):
        get_ffmpeg(home)
    say("ffmpeg", 1.0, "영상 처리 도구 준비됨")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # 예상 못 한 오류도 화면에 보이게
        import traceback
        sys.stderr.write(traceback.format_exc())
        fail(f"준비 중에 예상 못 한 오류가 났습니다: {e}")
