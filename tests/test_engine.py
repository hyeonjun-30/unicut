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
os.environ["UNICUT_OFFLINE"] = "1"  # 단위 시험은 외부 모델 다운로드 없이 오프라인에서도 항상 돌게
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
    check("미리보기는 브라우저 재생 가능한 mp4 (H.264 고속 재포장 또는 480p)",
          pi["vcodec"] == "h264" and "mp4" in pi["format"], pi)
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
                ("https://www.sooplive.com/station/parang1995", "soop_list"), ("https://play.sooplive.com/parang1995", "soop_list"),
                ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube_vod"), ("https://youtu.be/dQw4w9WgXcQ", "youtube_vod")]:
    check(f"주소 알아보기: {u.split('//')[1][:28]}… → {want}", fetcher.classify(u)[0] == want, fetcher.classify(u))
try:
    fetcher.classify("https://example.com/watch?v=x")
    check("미지원 사이트 주소는 거절", False)
except Exception as e:
    check("미지원 사이트 주소는 거절", "킥·숲·유튜브" in str(e), e)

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

# ---------- 1단계: 오디오 다차원 흥분 특징 · 채팅 지연 자동 추정 · 개인화 학습기 ----------
import numpy as np  # noqa: E402
from unicut import analyze, learner  # noqa: E402

feats = analyze.audio_features_per_second(str(WORK_DIR / f"p{pid}" / "audio.wav"))
check("오디오 특징 3종(loud/flux/pitch) 추출", all(k in feats and len(feats[k]) >= 239 for k in ("loud", "flux", "pitch")),
      {k: len(v) for k, v in feats.items()})
check("급변 구간(60~64초)의 flux 가 평상시(20~40초)보다 확연히 큼",
      float(feats["flux"][60:64].max()) > float(feats["flux"][20:40].mean()) * 2.0,
      (float(feats["flux"][60:64].max()), float(feats["flux"][20:40].mean())))
check("고음 흥분 구간(60~64초)의 pitch 가 평상시(20~40초)보다 확연히 높음",
      float(feats["pitch"][60:64].max()) > float(feats["pitch"][20:40].mean()) * 1.5,
      (float(feats["pitch"][60:64].max()), float(feats["pitch"][20:40].mean())))

tl = json.loads((WORK_DIR / f"p{pid}" / "timeline.json").read_text(encoding="utf-8"))
check("timeline.json 에 weights · chat_lead 기록", "weights" in tl and "chat_lead" in tl, list(tl.keys()))

# 인위적으로 9초 지연된 채팅 신호 자동 추정
ref = np.zeros(300, dtype=np.float32)
lag_chat = []
for peak in (40, 110, 180, 240):
    ref[peak:peak + 4] = 1.0
    for d in range(9, 13):
        for _ in range(6):
            lag_chat.append((float(peak + d), 0.0))
est = analyze.estimate_chat_lag(lag_chat, ref)
check("9초 지연 채팅 자동 추정 (±2초)", est is not None and abs(((est[0] + est[1]) / 2) - 9.0) <= 2.5, est)

# 무관한 균일 채팅은 기본값 폴백(None)
flat_ref = np.zeros(300, dtype=np.float32)
flat_chat = [(float(t), 0.0) for t in range(0, 300, 10)]
check("상관 없는 채팅은 None (기본값 폴백)", analyze.estimate_chat_lag(flat_chat, flat_ref) is None)

# Pairwise LTR 가중치 학습기: chat 높은 후보만 넣고, audio 높은 후보만 뺀 쌍
pairs = [({"audio": 0.2, "chat": 0.9, "speech": 0.4}, {"audio": 0.9, "chat": 0.1, "speech": 0.4}) for _ in range(12)]
w1, m1 = learner.fit_pairs(pairs, analyze.WEIGHTS)
w2, m2 = learner.fit_pairs(pairs, analyze.WEIGHTS)
check("개인화 학습: chat 가중치↑ · audio 가중치↓", w1["chat"] > analyze.WEIGHTS["chat"] and w1["audio"] < analyze.WEIGHTS["audio"], w1)
check("개인화 학습: 같은 데이터면 항상 동일(결정론적)", w1 == w2 and m1 == m2, (w1, w2))
check("개인화 학습: 쌍이 너무 적으면(3개) 기본값 유지", learner.fit_pairs(pairs[:3], analyze.WEIGHTS)[1]["active"] is False)
check("개인화 학습: DB 초기화(reset) 정상 동작", learner.reset(analyze.WEIGHTS)["active"] is False)

# 교차 신호 시너지: 2개 이상 동시에 터진 구간이 단일 신호만 터진 구간보다 높음
s_single = {"audio": np.array([0.8] * 10, dtype=np.float32), "chat": np.array([0.0] * 10, dtype=np.float32)}
s_both = {"audio": np.array([0.4] * 10, dtype=np.float32), "chat": np.array([0.4] * 10, dtype=np.float32)}
check("교차 신호 시너지: 동시 반응이 더 높은 점수",
      float(analyze.combine(s_both, {"audio": 1.0, "chat": 1.0})[5]) > float(analyze.combine(s_single, {"audio": 1.0, "chat": 1.0})[5]),
      (float(analyze.combine(s_both, {"audio": 1.0, "chat": 1.0})[5]), float(analyze.combine(s_single, {"audio": 1.0, "chat": 1.0})[5])))

# ---------- 2단계: 사양 계단식 Tier 0~3 · Silero VAD · MMR 다양성 · 컷 호흡 · 요구 문장 · YAMNet 파이프라인 ----------
from unicut import audio_ai  # noqa: E402

def _tier_of(ram, cores, dev, gpus):
    pr = hardware.Profile(os="Win", cpu="x", cores=cores, ram_gb=ram, gpus=gpus, whisper_device=dev)
    hardware.assign_ai_tier(pr)
    return pr.ai_tier

check("사양 계단 Tier 0 (최악 CPU 8GB)", _tier_of(8, 4, "cpu", []) == 0)
check("사양 계단 Tier 1 (GTX 1060 3GB)", _tier_of(16, 6, "cuda", [{"name": "GTX 1060", "vram_mb": 3072, "compute_cap": 6.1}]) == 1)
check("사양 계단 Tier 2 (RTX 3060 8GB)", _tier_of(16, 8, "cuda", [{"name": "RTX 3060", "vram_mb": 8192, "compute_cap": 8.6}]) == 2)
check("사양 계단 Tier 3 (RTX 4090 24GB)", _tier_of(32, 16, "cuda", [{"name": "RTX 4090", "vram_mb": 24576, "compute_cap": 8.9}]) == 3)

vad_arr, vad_spans = analyze.speech_activity_per_second(str(WORK_DIR / f"p{pid}" / "audio.wav"))
check("Silero VAD 스트리밍 실행 성공", len(vad_arr) >= 239 and isinstance(vad_spans, list), len(vad_arr))

# MMR 다양성 선택: 1등(40초, 소리형), 비슷한 2등(120초, 소리형 0.96), 다른 유형 3등(200초, 채팅형 0.90)
# MMR 이 켜지면 2순위에 채팅형(200초)이 소리형 중복(120초)보다 먼저 뽑혀야 함
mmr_sc = np.full(300, 0.05, dtype=np.float32)
mmr_a = np.zeros(300, dtype=np.float32)
mmr_c = np.zeros(300, dtype=np.float32)
mmr_sc[40], mmr_a[32:44], mmr_c[32:44] = 1.00, 1.0, 0.0
mmr_sc[120], mmr_a[112:124], mmr_c[112:124] = 0.95, 1.0, 0.0
mmr_sc[200], mmr_a[192:204], mmr_c[192:204] = 0.90, 0.0, 1.0
mmr_picks = analyze.pick_candidates(mmr_sc, {"audio": mmr_a, "chat": mmr_c}, 300.0, [], "short", diversity=True)
check("MMR 다양성: 1등 유지 & 2등에 다른 유형(채팅형 200초) 우선 선택",
      len(mmr_picks) >= 3 and int(mmr_picks[0]["peak"]) == 40 and int(mmr_picks[1]["peak"]) == 200,
      [int(x["peak"]) for x in mmr_picks[:3]])

# 컷 호흡 학습
b_learned = learner.fit_boundaries({"short": [(10.0, 8.0)] * 15, "highlight": []})
check("컷 호흡 학습: 사용자가 짧게 자른 평균(앞10/뒤8)에 수렴",
      b_learned.get("short", {}).get("before") == 10.0 and b_learned.get("short", {}).get("after") == 8.0, b_learned)

# 요구 문장 파싱 및 저장
prefs, applied = learner.set_prefs({"note": "30초 이하로 짧게, 웃음 위주, BGM 빼줘"})
check("요구 문장 파싱: 30초 이하 · BGM 감점 · 웃음 가점 자동 반영",
      prefs["max_short_sec"] == 30 and prefs["bgm_penalty"] is True and prefs["laugh_boost"] is True, (prefs, applied))
check("요구 설정이 active_shapes 쇼츠 최대 길이에 반영", learner.active_shapes(prefs)["short"]["max"] == 30)

# YAMNet ONNX 점수 계산 로직 (가짜 세션으로 웃음·BGM·1024차원 임베딩 검증)
class FakeYamnetSession:
    def get_inputs(self):
        return [N(name="waveform")]
    def run(self, _out, _feed):
        sc = np.zeros((10, 521), dtype=np.float32)
        sc[:, 13] = 0.85   # Laughter
        sc[:, 132] = 0.70  # Music
        emb = np.ones((10, 1024), dtype=np.float32)
        return [sc, emb]

ys = audio_ai.score_waveform(np.zeros(32000, dtype=np.float32), session=FakeYamnetSession())
check("YAMNet 점수 파싱: 웃음·BGM 경고·1024차원 정규화 임베딩",
      ys is not None and ys["laugh"] >= 0.8 and ys["bgm_warn"] is True and ys["embedding"].shape == (1024,)
      and abs(float(np.linalg.norm(ys["embedding"])) - 1.0) < 1e-4, ys and {k: v for k, v in ys.items() if k != "embedding"})

# ---------- 3단계: 비주얼 AI (화면 움직임 · 얼굴 crop_x 수학) · Premiere/DaVinci XML 내보내기 ----------
import xml.etree.ElementTree as ET  # noqa: E402
from unicut import export_xml, vision_ai  # noqa: E402

check("얼굴 위치 → 9:16 crop_x 매핑 (중앙=0.5, 좌측끝=0, 우측끝=1)",
      abs(vision_ai.face_x_to_crop_x(0.5, 1920, 1080) - 0.5) < 0.01
      and vision_ai.face_x_to_crop_x(0.05, 1920, 1080) == 0.0
      and vision_ai.face_x_to_crop_x(0.95, 1920, 1080) == 1.0,
      (vision_ai.face_x_to_crop_x(0.5, 1920, 1080), vision_ai.face_x_to_crop_x(0.05, 1920, 1080), vision_ai.face_x_to_crop_x(0.95, 1920, 1080)))

frames_test = vision_ai.sample_frames_bgr(str(video), 50.0, 65.0, max_frames=4)
check("ffmpeg 파이프로 640x640 BGR 프레임 추출", len(frames_test) >= 2 and frames_test[0].shape == (640, 640, 3), len(frames_test))
check("화면 움직임 점수 계산 (0~1)", 0.0 <= vision_ai.motion_score(frames_test) <= 1.0, vision_ai.motion_score(frames_test))
check("timeline.json 에 vision_ai_used 기록", tl.get("vision_ai_used") is True, tl.get("vision_ai_used"))

xml_outs = [o for o in outs if o["kind"] == "xml"]
check("내보내기 시 Premiere/DaVinci XML 자동 생성", len(xml_outs) == 1 and Path(xml_outs[0]["path"]).is_file(), xml_outs)
if xml_outs:
    xroot = ET.parse(xml_outs[0]["path"]).getroot()
    check("XMEML v5 유효성 및 clipitem 포함", xroot.tag == "xmeml" and len(xroot.findall(".//clipitem")) >= 2, xroot.tag)

# ---------- 4단계(v0.5.0): 예능·야방 브이로그 숏폼 연출 (4종 ASS · 3종 레이아웃 · 제목 띠 · 1.5초 훅 · 점프컷) ----------
from unicut import render  # noqa: E402

c_sample = db.candidates(pid, "short")[0]
check("후보에 자동 제목 초안이 채워짐", bool((c_sample.get("title") or "").strip()), c_sample.get("title"))

# 4종 스타일 ASS 생성 및 태그 확인
rich_demo = captions.relative_rich(
    [{"start": 10.0, "end": 12.0, "text": "와 대박 100만원!", "words": [
        {"start": 10.0, "end": 10.5, "word": "와"},
        {"start": 10.5, "end": 11.2, "word": "대박"},
        {"start": 11.2, "end": 12.0, "word": "100만원!"},
    ]}], 10.0,
)
for st_name in ("variety", "pop", "vlog", "clean"):
    ap = TMP / f"test_{st_name}.ass"
    render.write_ass(ap, rich_demo, vertical=True, style=st_name, title="베트남 현지 대박 순간", total_dur=15.0, hook_dur=1.5)
    atxt = ap.read_text(encoding="utf-8")
    check(f"ASS 스타일({st_name}) 제목 띠·훅 태그 생성", "TopTitle" in atxt and "잠시 후 하이라이트" in atxt)
check("예능(variety) ASS 에 실시간 단어 강조 태그 포함", r"\fscx105" in (TMP / "test_variety.ass").read_text(encoding="utf-8"))

# 실제 ffmpeg 렌더링: split(2분할) + pop 자막 + 상단 제목 띠 + 맨 앞 1.5초 훅
short_split = TMP / "short_split_hook.mp4"
c_test = {"id": 991, "kind": "short", "start": 55.0, "end": 67.0, "peak": 62.0, "crop_x": 0.3, "title": "실제 테스트 제목"}
lines_test = [{"start": 56.0, "end": 59.0, "text": "진짜 대박이다!"}]
render.render_short(
    str(video), c_test, lines_test, 1280, 720, short_split, TMP, prof, True,
    lambda _f: None, lambda: False,
    style="pop", layout="split", title_bar=True, hook=True, jumpcut=False,
)
si = probe(short_split)
check("2분할(split)+훅 쇼츠 실제 렌더링 1080x1920", (si["width"], si["height"]) == (1080, 1920), si)
check("맨 앞 1.5초 훅 적용 시 길이 증가 (12초→약 13.5초)", si["duration"] >= 13.0, si["duration"])
srt_hook = short_split.with_suffix(".srt").read_text(encoding="utf-8-sig")
check("훅 적용 시 SRT 자막 시각도 1.5초 밀림", "00:00:02,500" in srt_hook, srt_hook)

# 무음 점프컷: 유지 구간 압축 및 자막 재매핑 + 실제 렌더링
fake_vad = [{"start": 56.0, "end": 59.5}, {"start": 64.0, "end": 66.5}]
keeps = render.compute_jump_keeps(fake_vad, 55.0, 67.0)
check("무음 점프컷: 긴 정적 압축해 2개 구간 유지", len(keeps) == 2 and sum(e - s for s, e in keeps) < 9.5, keeps)
remapped = captions.remap_rich([{"start": 9.5, "end": 11.0, "text": "뒷부분 말", "words": []}], keeps)
check("무음 점프컷: 뒷부분 자막 시각이 앞쪽으로 재매핑", remapped and remapped[0]["start"] < 6.0, remapped)

short_jump = TMP / "short_jump_vlog.mp4"
render.render_short(
    str(video), c_test, lines_test, 1280, 720, short_jump, TMP, prof, True,
    lambda _f: None, lambda: False,
    style="vlog", layout="crop", title_bar=True, hook=False, jumpcut=True, vad_spans=fake_vad,
)
ji = probe(short_jump)
check("점프컷+브이로그(vlog)+crop 실제 렌더링 및 길이 단축",
      (ji["width"], ji["height"]) == (1080, 1920) and ji["duration"] < 9.5, ji)

# ---------- 5단계(v0.6.0): 색보정·피크 줌인·괄호 추임새·팝 SFX·BGM 오토 덕킹·외국어 혼용·로컬 LLM ----------
from unicut import llm, sfx  # noqa: E402

pop_wav = sfx.ensure_pop_sfx()
check("내장 무료 팝 효과음(pop.wav) 생성", pop_wav.is_file() and pop_wav.stat().st_size > 10000, pop_wav)

# 가짜 BGM 파일(2초 루프 WAV) 생성 후 풀옵션 렌더링 검증: 웜톤 색보정 + 피크 줌인 + 괄호 추임새 + 팝 SFX + BGM 오토 덕킹
bgm_wav = TMP / "test_bgm.wav"
sfx._write_stereo_wav(bgm_wav, (0.2 * np.sin(2 * np.pi * 330 * np.linspace(0, 2, 96000, endpoint=False))).astype(np.float32))
short_full = TMP / "short_full_v06.mp4"
render.render_short(
    str(video), c_test, lines_test, 1280, 720, short_full, TMP, prof, True,
    lambda _f: None, lambda: False,
    style="variety", layout="blur", title_bar=True, hook=True, jumpcut=False,
    color_look="warm", peak_zoom=True, callout_on=True, use_sfx=True, bgm_path=str(bgm_wav),
)
fi = probe(short_full)
check("풀옵션(웜톤+피크줌인+추임새+SFX+BGM덕킹) 실제 렌더링 1080x1920",
      (fi["width"], fi["height"]) == (1080, 1920) and fi["duration"] >= 13.0, fi)
check("괄호 추임새 ASS 생성 확인", "Callout" in (TMP / "short_991.ass").read_text(encoding="utf-8"))

# 외국어 혼용 옵션 검증
opt_auto = transcribe._options(prof, "우니쿤", lang_mode="auto")
opt_ko = transcribe._options(prof, "우니쿤", lang_mode="ko")
check("방송 언어 옵션: auto(외국어 혼용)는 language=None, ko는 'ko'",
      opt_auto["language"] is None and opt_ko["language"] == "ko", (opt_auto["language"], opt_ko["language"]))

# 로컬 LLM 추천 (오프라인 환경에서도 규칙 기반 제목 3개 안전 폴백)
sug = llm.suggest_titles_and_story(c_sample, lines_test)
check("로컬 LLM(또는 폴백) 제목 3개 추천", len(sug["titles"]) >= 2 and sug["source"] in ("ollama", "rule"), sug)

# ---------- 6단계(v0.7.0): 올인원 플랫폼 — 무료 에셋(폰트·SFX 10종·BGM 4종)·프리셋·중간 자르기·배속·다중 SFX ----------
from unicut import assets, presets  # noqa: E402

cat = assets.catalog()
check("무료 에셋 허브: 폰트 5종 · SFX 10종 · BGM 4종",
      len(cat["fonts"]) == 5 and len(cat["sfx"]) == 10 and len(cat["bgm"]) == 4,
      (len(cat["fonts"]), len(cat["sfx"]), len(cat["bgm"])))

sfx_ok = all(sfx.ensure_sfx(x["id"]).is_file() for x in sfx.SFX_CATALOG)
bgm_ok = all(sfx.ensure_bgm(x["id"]).is_file() for x in sfx.BGM_CATALOG)
check("무료 내장 효과음 10종 전부 WAV 합성 성공", sfx_ok)
check("무료 내장 BGM 4종 전부 WAV 합성 성공", bgm_ok)

p_saved = presets.save_custom("내 테스트 프리셋", {"short_style": "pop", "short_font": "jua"})
check("스타일 프리셋 저장 및 조회", any(x["id"] == p_saved["id"] for x in presets.list_all()))
presets.delete_custom(p_saved["id"])
check("스타일 프리셋 삭제", not any(x["id"] == p_saved["id"] for x in presets.list_all()))

# 중간 자르기(cuts) + 1.25x 배속 + 타임라인 다중 SFX + 내장 무료 BGM 오토 덕킹 풀 렌더링
c_edit = {
    "id": 992, "kind": "short", "start": 55.0, "end": 67.0, "peak": 62.0, "crop_x": 0.5, "title": "스튜디오 테스트",
    "edit_ops": {
        "cuts": [[58.0, 61.0]],  # 12초 중 3초 중간 삭제 → 9초
        "speed": 1.25,           # 9초 / 1.25 = 약 7.2초
        "sfx": [{"t": 56.5, "id": "boing", "vol": 0.5}, {"t": 63.0, "id": "boom", "vol": 0.5}],
    },
}
short_studio = TMP / "short_studio_v07.mp4"
render.render_short(
    str(video), c_edit, lines_test, 1280, 720, short_studio, TMP, prof, True,
    lambda _f: None, lambda: False,
    style="variety", layout="blur", title_bar=True, hook=False, jumpcut=False,
    color_look="night", peak_zoom=False, callout_on=True, use_sfx=False, bgm_id="lofi_warm", font_id="system",
)
sti = probe(short_studio)
check("중간 자르기(3초)+1.25배속+다중SFX+내장BGM 렌더링 (1080x1920, 약 7.2초)",
      (sti["width"], sti["height"]) == (1080, 1920) and 6.5 <= sti["duration"] <= 8.0, sti)

# ---------- 7단계(v0.8.0): 3대 영상 AI 조합 — CLIP 시각 의미 임베딩 · 시각 MMR · 비전 LLM 프레임 추출 ----------
from unicut import clip_ai  # noqa: E402

blob = clip_ai.preprocess_bgr_frames(frames_test[:2])
check("CLIP 전처리: [N, 3, 224, 224] float32 정규화", blob.shape == (2, 3, 224, 224) and blob.dtype == np.float32, blob.shape)

class FakeClipSession:
    def get_inputs(self):
        return [N(name="pixel_values")]
    def run(self, _out, feed):
        n = feed["pixel_values"].shape[0]
        arr = np.zeros((n, 512), dtype=np.float32)
        arr[0, 0] = 1.0
        if n > 1:
            arr[1:, 1] = 1.0  # 프레임 0과 직교(완전 다른 장면) → semantic_change = 1.0
        return [arr]

cres = clip_ai.encode_frames(frames_test[:2], session=FakeClipSession())
check("CLIP 인코딩: 512차원 정규화 임베딩 + 장면 의미 급변도",
      cres is not None and cres["embedding"].shape == (512,) and cres["semantic_change"] >= 0.9, cres and cres["semantic_change"])

# 시각 MMR: 1등(v1), 2등 후보(v1과 동일 0.95점), 3등 후보(v2 직교 0.90점) → 2순위에 시각적으로 다른 3등이 올라와야 함
v1 = np.zeros(512, dtype=np.float32); v1[0] = 1.0
v2 = np.zeros(512, dtype=np.float32); v2[1] = 1.0
it1, it2, it3 = {"id": 1, "score": 1.0}, {"id": 2, "score": 0.95}, {"id": 3, "score": 0.90}
reranked = clip_ai.visual_mmr_rerank([it1, it2, it3], {id(it1): v1, id(it2): v1, id(it3): v2}, count=3)
check("CLIP 시각 MMR 다양성: 1등 유지 & 2등에 시각적으로 다른 장면 우선 선택",
      [x["id"] for x in reranked[:2]] == [1, 3], [x["id"] for x in reranked])

b64_frames = llm._extract_jpeg_frames_b64(str(video), 50.0, 60.0, 70.0)
check("비전 LLM(Ollama)용 대표 JPEG 3장 추출 성공", len(b64_frames) == 3 and all(len(x) > 500 for x in b64_frames), len(b64_frames))

# ---------- 8단계(v0.8.0 품질 보정): 컷 앞 정적 제거 · 환각 차단 · vlog 박스 떨림 방지 · 어절 제목 · 고속 미리보기 ----------
check("Whisper 환각 필터: 반복·프롬프트 유출·저신뢰 차단 & 정상 문장 통과",
      transcribe.is_hallucination("앤옴? 앤옴? 앤옴? 앤옴? 어 뭐야?")
      and transcribe.is_hallucination("현지어·일상 브이로그 대화입니다.")
      and transcribe.is_hallucination("정상 문장", no_speech_prob=0.8, avg_logprob=-0.6)
      and not transcribe.is_hallucination("와 여기 야시장 진짜 미쳤다!"))
check("Whisper 옵션: initial_prompt 미사용(환각 유출 방지)", "initial_prompt" not in opt_auto and "initial_prompt" not in opt_ko)

# 맨 앞 5.8초 빈 정적이 있는 구간 → 첫 발화 직전(5.45초 부근)으로 자동 당김
dead_segs = [{"start": 5.83, "end": 8.5, "text": "자 시작합니다"}, {"start": 9.0, "end": 22.0, "text": "대박 사건"}]
a_trim, b_trim = analyze._trim_leading_dead_air(0.0, 26.0, dead_segs, 60.0, 15.0, 59.0)
check("컷 시작 앞 빈 정적(5.8초) 자동 제거", 5.0 <= a_trim <= 5.7 and (b_trim - a_trim) >= 15.0, (a_trim, b_trim))

# vlog 박스 자막은 크기 확대(\fscx) 없이 색상만 강조
vlog_line = render._format_words_line([{"word": "호치민"}, {"word": "야시장"}], 0, "vlog", True)
check("vlog 자막 박스 떨림 방지(\\fscx 미포함)", r"\fscx" not in vlog_line, vlog_line)

# 자동 제목: 문장부호/어절 단위 깔끔한 절단
t_clean = captions.auto_title({"peak": 10.0}, [{"start": 9.0, "end": 11.0, "text": "야, 너 오늘 출근하냐? 카톡으로 물어봤어"}])
check("자동 제목 어절/문장부호 단위 절단", t_clean == "야, 너 오늘 출근하냐?", t_clean)

# 고속 미리보기 remux 검증 (h264 + aac)
prev_fast = TMP / "preview_fast.mp4"
render.make_preview(str(video), probe(video), prev_fast, prof, lambda _f: None, lambda: False)
check("미리보기 H.264 고속 재포장(-c copy) 성공", prev_fast.is_file() and prev_fast.stat().st_size > 10000)

# ---------- 9단계(v0.8.0 재미 엔진): 킥 채팅 자동 탐지 · AI 재미 심사위원 ----------
u_got = fetcher.extract_kick_uuid("[2026-12-29] Vietnam [01a2c1b9-f7c0-757d-99f3-cb9ae811ea29].mp4")
check("킥 VOD 파일명에서 UUID 자동 추출", u_got == "01a2c1b9-f7c0-757d-99f3-cb9ae811ea29", u_got)

# 동반 채팅 파일 자동 탐지
comp_v = TMP / "kick_vod [11111111-2222-3333-4444-555555555555].mp4"
comp_c = TMP / "kick_chat_11111111-2222-3333-4444-555555555555.json"
comp_v.write_bytes(b"0")
comp_c.write_text('[{"offset": 10.0, "text": "ㅋㅋㅋ"}]', encoding="utf-8")
check("영상 옆 동반 채팅 파일 UUID 기반 자동 탐지", fetcher.find_companion_chat(str(comp_v)) == str(comp_c))

# AI 재미 심사위원: 대사 1줄 멍때림·후원안내·환각은 낮고, 티키타카 에피소드는 높음
sc_boring, _ = llm.rule_fun_score({"start": 0, "end": 35, "text": "만원짜리 해야 만원으로 쏘셔야 된다니까"}, [
    {"start": 10, "end": 15, "text": "만원짜리 해야 만원으로 쏘셔야 된다니까"}
])
sc_empty, _ = llm.rule_fun_score({"start": 0, "end": 35, "text": "여기 있구나"}, [{"start": 12, "end": 14, "text": "여기 있구나"}])
sc_hall, _ = llm.rule_fun_score({"start": 0, "end": 35, "text": "앤옴? 앤옴? 앤옴? 앤옴?"}, [{"start": 5, "end": 9, "text": "앤옴? 앤옴? 앤옴? 앤옴?"}])
sc_fun, _ = llm.rule_fun_score({"start": 0, "end": 26, "text": "", "reasons": {"laugh": 0.45}}, [
    {"start": 1, "end": 4, "text": "야 여기 현지 야시장 대박인데?"},
    {"start": 5, "end": 8, "text": "진짜 얼마야 이거? 5천원이라고?!"},
    {"start": 9, "end": 13, "text": "와 미쳤다 완전 사기 아니야 ㅋㅋㅋ"},
    {"start": 14, "end": 19, "text": "아니 사장님이 서비스로 하나 더 줬어!"},
])
check("AI 재미 심사위원: 티키타카 에피소드 > 후원안내·멍때림·환각",
      sc_fun >= 7.5 and sc_boring <= 4.5 and sc_empty <= 3.0 and sc_hall <= 1.5,
      (sc_fun, sc_boring, sc_empty, sc_hall))

# ---------- 10단계(v0.9.0): 썸네일 자동 생성기 · 편집자 드립 자막 · 대사 기준 공백 컷 ----------
from unicut import thumbnail  # noqa: E402

th_v = TMP / "thumb_short.jpg"
th_h = TMP / "thumb_hl.jpg"
thumbnail.render_thumbnail(str(video), th_v, TMP, "베트남 길거리 충격 반전", 50.0, 60.0, 70.0, 1280, 720, 0.5, vertical=True, badge="충격 반전", font_id="system")
thumbnail.render_thumbnail(str(video), th_h, TMP, "호치민 야방 레전드 모음", 50.0, 60.0, 70.0, 1280, 720, 0.5, vertical=False, badge="레전드", font_id="system")
check("세로 쇼츠 썸네일(1080x1920) 자동 생성", th_v.is_file() and th_v.stat().st_size > 15000, th_v.exists())
check("가로 유튜브 썸네일(1280x720) 자동 생성", th_h.is_file() and th_h.stat().st_size > 15000, th_h.exists())
check("편집자 1인칭 드립 자막 상황별 선택",
      render._callout_for({}, [{"text": "이거 만원이라고?"}]) == "(이 가격 실화냐...)"
      and render._callout_for({}, [{"text": "번호 땄어 출근하냐"}]) == "(텐션 급상승 ㄷㄷ)")
keeps_lines = render.compute_jump_keeps(None, 0.0, 20.0, lines=[{"start": 1.0, "end": 5.0}, {"start": 12.0, "end": 18.0}])
check("대사 기준 자동 중간 공백 컷 (7초 빈 구간 압축)", len(keeps_lines) == 2 and sum(e - s for s, e in keeps_lines) < 13.0, keeps_lines)

class FakeU2NetSession:
    def get_inputs(self):
        return [N(name="input.1")]
    def run(self, _out, _feed):
        m = np.zeros((1, 1, 320, 320), dtype=np.float32)
        m[0, 0, 80:260, 100:220] = 1.0
        return [m]

a_pgm, o_pgm = TMP / "test_a.pgm", TMP / "test_o.pgm"
ok_cut = thumbnail.extract_cutout_masks(np.zeros((320, 320, 3), dtype=np.uint8), a_pgm, o_pgm, session=FakeU2NetSession())
check("U2-Netp 인물 누끼 + 흰 테두리 스티커 마스크 생성", ok_cut and a_pgm.is_file() and o_pgm.is_file())

# ---------- 11단계(v1.0.0): 말로 편집(FFmpeg Skill) · NG/필러 삭제(Ghost Editor) · 모션 그래픽(배너/아웃트로) ----------
from unicut import nl_edit  # noqa: E402

ch, nnotes = nl_edit.parse_edit_command(
    "앞 2초 잘라, 1.2배속, 잡음 제거, 밝게, NG 삭제, 배너 '호치민 1군', 구독 아웃트로",
    {"start": 10.0, "end": 40.0, "edit_ops": {}},
)
ops_p = ch.get("edit_ops") or {}
check("말로 편집 파싱: 앞2초컷·1.2x·잡음제거·밝기·NG삭제·모션배너·아웃트로",
      ch.get("start") == 12.0 and ops_p.get("speed") == 1.2 and ops_p.get("denoise") is True
      and ops_p.get("ng_cut") is True and ops_p.get("lower_third") == "호치민 1군" and ops_p.get("outro") is True,
      (ch, nnotes))

ng = render.detect_ng_cuts([
    {"start": 1.0, "end": 1.6, "text": "어..."},
    {"start": 2.0, "end": 3.5, "text": "오늘 베트남 야시장에"},
    {"start": 3.8, "end": 6.5, "text": "오늘 베트남 야시장에 진짜 대박 사건이 터졌어"},
])
check("Ghost Editor 식 NG·필러 자동 감지 (단독 필러 + 말더듬 재시작 2건)", len(ng) == 2, ng)

motion_ass = TMP / "test_motion.ass"
render.write_ass(motion_ass, rich_demo, vertical=True, style="variety", title="테스트", total_dur=15.0,
                 lower_third="호치민 1군", outro=True)
mtxt = motion_ass.read_text(encoding="utf-8")
check("경량 모션 그래픽 ASS: 슬라이드 배너(LowerThird) + 구독 아웃트로(Outro)",
      "LowerThird" in mtxt and "LIVE | 호치민 1군" in mtxt and "Outro" in mtxt and "구독" in mtxt)

# ---------- 12단계(v1.1.0): 도입부 후킹 배너 · 피크 쉐이크 · 원클릭 풀코스 ----------
ih_ass = TMP / "test_intro_hook.ass"
render.write_ass(ih_ass, rich_demo, vertical=True, style="variety", title="테스트", total_dur=15.0,
                 intro_hook=render._intro_hook_for({}, [{"text": "반전 충격 실화"}]))
ihtxt = ih_ass.read_text(encoding="utf-8")
check("도입부 2초 후킹 배너(IntroHook) ASS 생성", "IntroHook" in ihtxt and "끝까지 보세요" in ihtxt)

print(f"\n실패 {len(fails)}건", fails)
sys.exit(1 if fails else 0)
