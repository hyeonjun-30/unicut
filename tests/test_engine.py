"""unicut 엔진 시험 — 가짜 방송 영상을 만들어서 분석 → 후보 → 내보내기까지 돌립니다.

  .venv\\Scripts\\python.exe tests\\test_engine.py

음성 인식은 가짜 모델로 바꿔 끼웁니다 (진짜 모델은 처음 켤 때 인터넷으로 받아야 해서).
가짜 모델은 "들은 구간 3초 지점에 '유니쿤 와 대박'" 이라고 답합니다 — 빠른 모드에서 구간 위치가 맞게 붙는지 봅니다.
진짜 data 폴더는 건드리지 않고 tests\\_tmp 에서만 돌립니다.
"""
import csv
import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = HERE / "_tmp"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir()
os.environ["UNICUT_HOME"] = str(TMP)
sys.path.insert(0, str(HERE.parent))

from types import SimpleNamespace as N  # noqa: E402

from unicut import db, hardware, pipeline, transcribe  # noqa: E402
from unicut.media import probe, run_ffmpeg  # noqa: E402
from unicut.paths import WORK_DIR  # noqa: E402

calls = []


class FakeModel:
    def transcribe(self, audio, **opt):
        calls.append({"len": len(audio) / 16000 if hasattr(audio, "__len__") and not isinstance(audio, str) else "file",
                      "hotwords": opt.get("hotwords", "")})
        dur = len(audio) / 16000 if not isinstance(audio, str) else 240
        segs = []
        for t0 in range(3, int(dur) - 2, 6):  # 6초마다 한 문장
            words = [N(start=t0 + i * 0.6, end=t0 + i * 0.6 + 0.5, word=" " + w) for i, w in enumerate(["유니쿤", "와", "대박"])]
            segs.append(N(start=float(t0), end=t0 + 1.9, text=" 유니쿤 와 대박", words=words))
        return iter(segs), None


transcribe.load_model = lambda profile: FakeModel()

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        fails.append(name)


def make_video(path, w, h, dur, bursts):
    expr = "0.03*sin(2*PI*220*t)" + "".join(
        f"+if(between(t,{a},{b}),0.6*sin(2*PI*600*t)*abs(sin(2*PI*3*t)),0)" for a, b in bursts)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s={w}x{h}:r=30:d={dur}", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=44100:d={dur}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "32", "-c:a", "aac", "-shortest", str(path)], check=True)


def run_all():
    while True:
        j = db.claim_next()
        if not j:
            return
        pipeline.run_job(j)


random.seed(1)
video = TMP / "stream.mp4"
make_video(video, 1280, 720, 240, [(60, 64), (150, 153), (205, 207)])
chat = [{"offset": t + random.random(), "message": "ㅎㅇ"} for t in range(240) for _ in range(random.randint(0, 1))]
chat += [{"offset": t + random.random(), "message": "ㅋㅋㅋ"} for t in range(155, 170) for _ in range(8)]
(TMP / "chat.json").write_text(json.dumps({"messages": chat}, ensure_ascii=False), encoding="utf-8")
with open(TMP / "donations.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["후원 시각", "닉네임", "금액"])
    for s in (80, 82, 85, 88):
        w.writerow([f"2026-12-29 21:{s // 60:02d}:{s % 60:02d}", "팬", "10,000원"])

db.init()
prof = hardware.detect()
check("사양 확인 — 인코더 하나 이상", bool(prof.encoder), prof.notes)

pid = db.create_project(name="시험 방송", video_path=str(video), chat_path=str(TMP / "chat.json"),
                        donation_path=str(TMP / "donations.csv"), started_at="2026-12-29 21:00:00")
db.add_correction("유니쿤", "우니쿤")
db.enqueue(pid, "analyze", {"speech_mode": "fast"})
run_all()
job = db.jobs_for(pid)[0]
check("분석 끝 (빠른 모드)", job["status"] == "done", job)
sh = db.candidates(pid, "short")
check("쇼츠 후보가 나옴", len(sh) >= 2, sh)
check("후원 몰린 곳(60초 근처) 이 후보에 있음", any(40 <= c["peak"] <= 80 for c in sh), [c["peak"] for c in sh])
check("채팅 몰린 곳(150초 근처) 이 후보에 있음", any(140 <= c["peak"] <= 165 for c in sh), [c["peak"] for c in sh])
check("쇼츠 길이 15~59초", all(15 <= c["end"] - c["start"] <= 59.5 for c in sh), [(c["start"], c["end"]) for c in sh])
wins = json.loads((WORK_DIR / f"p{pid}" / "windows.json").read_text(encoding="utf-8"))
heard = sum(c["len"] for c in calls if c["len"] != "file")
check("빠른 모드: 방송 전체(240초)보다 적게 들음", 0 < heard < 240, (heard, wins))
check("음성 인식에 사전 단어를 알려줌", any("우니쿤" in c["hotwords"] for c in calls), calls[:1])
segs = json.loads((WORK_DIR / f"p{pid}" / "transcript.json").read_text(encoding="utf-8"))
check("알아들은 문장이 모두 들은 구간 안에 붙음", segs and all(any(w[0] <= s["start"] <= w[1] for w in wins) for s in segs), segs[:2])
check("모든 후보가 들은 구간 안", all(any(w[0] <= c["peak"] <= w[1] for w in wins) for c in db.candidates(pid)), wins)
check("후보 미리보기 글에 사전 적용", any("우니쿤" in c["text"] for c in db.candidates(pid)) and not any("유니쿤" in c["text"] for c in db.candidates(pid)), [c["text"] for c in sh][:2])

n_calls = len(calls)
db.enqueue(pid, "analyze", {"speech_mode": "fast"})
run_all()
check("다시 고르기: 소리 꺼내기를 건너뜀", "audio" in db.jobs_for(pid)[0]["done_stages"])
check("다시 고르기: 이미 들은 구간은 다시 안 들음", len(calls) == n_calls, len(calls) - n_calls)
check("말 신호가 들어감", "speech" in db.candidates(pid, "short")[0]["reasons"])

# 사람이 자막을 고침 → 영상 자막·SRT 에 그대로
c1 = db.candidates(pid, "short")[0]
from unicut import captions  # noqa: E402
auto = captions.lines_for(c1, segs, db.corrections())
check("자동 자막 줄이 생김", len(auto) >= 1, auto)
edited = [{"start": auto[0]["start"], "end": auto[0]["end"], "text": "직접 고친 자막"}] if auto else []
db.set_captions(c1["id"], captions.clean_lines(edited + [{"start": -5, "end": 1, "text": "구간 밖"}], c1["start"], c1["end"]))
check("구간 밖 줄은 버림", len(db.get_candidate(c1["id"])["captions"]) == len(edited))

db.enqueue(pid, "render", {"shorts": True, "highlight": True})
run_all()
outs = db.outputs(pid)
check("내보내기 끝", db.jobs_for(pid)[0]["status"] == "done", db.jobs_for(pid)[0])
shorts = [o for o in outs if o["kind"] == "short"]
hl = [o for o in outs if o["kind"] == "highlight"]
check("쇼츠 파일 생김", len(shorts) >= 2, outs)
first = sorted(shorts, key=lambda o: o["path"])[0]["path"]
srt = Path(first).with_suffix(".srt")
check("쇼츠 SRT 같이 생김", srt.exists())
check("SRT 에 고친 자막이 들어감", srt.exists() and "직접 고친 자막" in srt.read_text(encoding="utf-8-sig"))
r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", first, "-af", "ebur128", "-f", "null", "-"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
import re  # noqa: E402
m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
lufs = float(m[-1]) if m else 0
check("쇼츠 음량이 -14 LUFS 근처 (±3)", -17 <= lufs <= -11, lufs)
if shorts:
    info = probe(shorts[0]["path"])
    check("쇼츠는 1080x1920", (info["width"], info["height"]) == (1080, 1920), info)
if hl:
    info = probe(hl[0]["path"])
    check("하이라이트는 1920x1080", (info["width"], info["height"]) == (1920, 1080), info)
    total = sum(c["end"] - c["start"] for c in db.candidates(pid, "highlight") if c["picked"])
    check("하이라이트 길이 = 고른 구간 합", abs(info["duration"] - total) < 2, (info["duration"], total))
    check("하이라이트 SRT 같이 생김", Path(hl[0]["path"]).with_suffix(".srt").exists())

# 휴대폰 세로 방송은 자르지 않음
phone = TMP / "phone.ts"  # 킥 다운로드처럼 .ts — 브라우저가 못 트는 형식
make_video(TMP / "phone.mp4", 720, 1280, 90, [(40, 43)])
run_ffmpeg(["-i", str(TMP / "phone.mp4"), "-c", "copy", "-f", "mpegts", str(phone)], 90)
pid2 = db.create_project(name="폰 방송", video_path=str(phone))
db.enqueue(pid2, "analyze", {"speech_mode": "off"})
run_all()
prev = WORK_DIR / f"p{pid2}" / "preview.mp4"
check(".ts 원본이면 미리보기 영상을 만듦", prev.exists())
if prev.exists():
    pi = probe(prev)
    check("미리보기는 짧은 쪽 480", min(pi["width"], pi["height"]) == 480, pi)
check(".mp4 원본은 미리보기를 안 만듦 (시간 아끼기)", not (WORK_DIR / f"p{pid}" / "preview.mp4").exists())
db.enqueue(pid2, "render", {"shorts": True, "highlight": False})
run_all()
o2 = db.outputs(pid2)
check("세로 원본 쇼츠도 1080x1920", o2 and (probe(o2[0]["path"])["width"], probe(o2[0]["path"])["height"]) == (1080, 1920), o2)

# ---------- 0.3: 우니우니 정산 CSV (우니우니 src/hype.js donationsCsv 와 같은 모양) ----------
from unicut import importers  # noqa: E402
uni = TMP / "uniuni-donations-2026-12-29.csv"
uni.write_text("\ufeff" + "\r\n".join([
    "일시(KST),플랫폼,귀속멤버,닉네임,수량,환산금액(원),메시지,표시여부",
    "2026-12-29 21:01:20,계좌이체,,팬1,,10000,굿,표시됨",
    "2026-12-29 21:01:25,킥 후원,,fan2,100,1000,,표시됨",
    '"2026-12-29 21:02:00",별풍선,,"팬,3",50,5000,"메시지, 쉼표",표시 전',
    "2026-12-29 20:59:00,계좌이체,,방송전,,1000,,표시됨"]), encoding="utf-8")
ev = importers.load_events(uni, "2026-12-29 21:00:00", 240, "후원")
check("우니우니 CSV: 시각·금액을 읽음 (방송 전 후원은 뺌)", ev == [(80.0, 10000.0), (85.0, 1000.0), (120.0, 5000.0)], ev)

# ---------- 0.3: 주소로 받기 (이 PC 안의 작은 웹서버로 같은 경로를 시험) ----------
import functools  # noqa: E402
import http.server  # noqa: E402
import threading  # noqa: E402
srv_dir = TMP / "web"
srv_dir.mkdir()
shutil.copy(TMP / "phone.mp4", srv_dir / "vod.mp4")
class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # 받는 쪽이 먼저 끊는 건 정상 (크기만 보고 끊음)


httpd = QuietServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(srv_dir)))
threading.Thread(target=httpd.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{httpd.server_address[1]}/vod.mp4"
db.set_setting("download_dir", str(TMP / "받은영상"))
(TMP / "받은영상").mkdir(exist_ok=True)
pid4 = db.create_project(name="받는 중 — vod", source_url=url, status="downloading")
db.enqueue(pid4, "download", {"url": url, "speech_mode": "off"})
run_all()
p4 = db.get_project(pid4)
jobs4 = db.jobs_for(pid4)
check("받기 끝", any(j["kind"] == "download" and j["status"] == "done" for j in jobs4), jobs4)
check("받은 영상이 받을 폴더에 생김", p4["video_path"] and Path(p4["video_path"]).is_file() and Path(p4["video_path"]).parent == TMP / "받은영상", p4)
check("받은 뒤 분석이 자동으로 이어짐", any(j["kind"] == "analyze" and j["status"] == "done" for j in jobs4), jobs4)
check("받은 영상 이름으로 프로젝트 이름이 바뀜", not p4["name"].startswith("받는 중"), p4["name"])
httpd.shutdown()

from unicut import fetcher  # noqa: E402
for u, want in [("https://kick.com/Unikun52/videos/6BAC253B-0a1f-404d-a5af-43ac879d28e6", "kick_vod"),
                ("https://kick.com/Unikun52", "kick_list"), ("https://vod.sooplive.com/player/123456", "soop_vod"),
                ("https://www.sooplive.com/station/parang1995", "soop_list"), ("https://play.sooplive.com/parang1995", "soop_list")]:
    check(f"주소 알아보기: {u.split('//')[1][:28]}… → {want}", fetcher.classify(u)[0] == want, fetcher.classify(u))
try:
    fetcher.classify("https://youtube.com/watch?v=x")
    check("킥·숲이 아닌 주소는 거절", False)
except Exception as e:
    check("킥·숲이 아닌 주소는 거절", "킥·숲" in str(e), e)

# ---------- 0.3: 폴더 감시 ----------
from unicut import watcher  # noqa: E402
wdir = TMP / "watch"
wdir.mkdir()
db.set_setting("watch", {"on": True, "dir": str(wdir), "since": 0, "speech_mode": "off"})
shutil.copy(TMP / "phone.mp4", wdir / "새 방송.mp4")
first = watcher.scan_once()
check("감시: 처음 본 파일은 크기가 그대로인지 한 번 더 봄", first == [], first)
second = watcher.scan_once()
check("감시: 새 영상으로 프로젝트를 만듦", len(second) == 1, second)
check("감시: 같은 파일은 두 번 안 만듦", watcher.scan_once() == [])
run_all()
check("감시로 만든 프로젝트가 분석까지 됨", db.jobs_for(second[0])[0]["status"] == "done" if second else False)

# 멈추기
pid3 = db.create_project(name="멈춤 시험", video_path=str(video))
jid = db.enqueue(pid3, "analyze", {"speech_mode": "off"})
db.request_cancel(jid)
check("대기 중에 멈추면 바로 취소", db.get_job(jid)["status"] == "cancelled")

print(f"\n실패 {len(fails)}건", fails)
sys.exit(1 if fails else 0)
