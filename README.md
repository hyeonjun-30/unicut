# unicut

**[한국어](#한국어) | [English](#english)**

[![Latest Release](https://img.shields.io/github/v/release/hyeonjun-30/unicut?label=Download)](https://github.com/hyeonjun-30/unicut/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)
![Local AI](https://img.shields.io/badge/AI-100%25%20Local%20%2F%20No%20Server-brightgreen)

---

## 한국어

**unicut**은 긴 방송 다시보기·브이로그 영상(3시간 이상도 가능)에서 재미있는 순간을 자동으로 찾아 **세로 쇼츠(1080×1920, 예능 자막 포함)**, **가로 하이라이트 모음(1920×1080)**, **Premiere Pro / DaVinci Resolve 편집용 타임라인 XML**까지 한 번에 만들어 주는 **Windows 전용 100% 로컬 데스크톱 앱**입니다.

- **서버 없음 · 구독료 없음**: 영상과 자막은 사용자 PC 밖으로 나가지 않습니다.
- **저사양 PC 최적화**: GTX 1060 3GB, RAM 8GB 환경에서도 돌아가도록 설계되었으며, 사양이 높은 PC(RTX 3060/4090 등)에서는 더 큰 AI 모델과 고속 연산으로 자동 업그레이드됩니다.

### 주요 기능

#### 1. 멀티모달 로컬 AI 하이라이트 선별
- **음향 흥분 분석 + Silero VAD**: 단순 볼륨(RMS)뿐 아니라 음향 급변(Spectral Flux), 목소리 톤 상승(Pitch), 발화 활동도(Silero VAD)를 분석합니다.
- **오디오 이벤트 AI (YAMNet ONNX)**: 웃음·환호·박수 구간에 가점을 주고, 저작권 배경음악(BGM) 구간에는 경고 배지를 표시합니다.
- **비주얼 AI (YuNet · CLIP ViT-B/32 ONNX)**: 화면 움직임과 장면 의미 급변도(CLIP)를 분석하고, 가로 영상을 세로 쇼츠로 자를 때 인물 얼굴을 자동 추적해 중앙에 맞춥니다.
- **AI 재미 심사위원 & 로컬 LLM (Ollama `gemma3:4b` 등)**: Whisper 환각·단순 후원 멘트·멍때림 구간을 자동 탈락시키고, 대사·장면 문맥을 읽어 에피소드 위주로 선별·제목 3개를 추천합니다.
- **채팅·후원 연동 & 지연 자동 보정**: 킥(Kick) 동반 채팅 자동 탐지 및 후원 정산 CSV를 함께 넣으면 시청자 반응 지연 시간을 자동으로 계산해 진짜 터진 장면을 찾습니다.
- **시각·오디오 MMR 다양성 & 완전 자동 개인화 학습**: 비슷한 장면만 몰리지 않게 골고루 선별하며, `넣기/빼기`와 구간 조절이 쌓일수록 내 취향(가중치·컷 호흡·소리/화면 분위기)을 자동으로 학습합니다.

#### 2. 중급 편집자 수준 쇼츠 · 썸네일 스튜디오 (`v1.2.0`)
- **말로 시키는 AI 편집 명령창**: `"앞 2초 잘라, 1.15배속, 잡음 제거, NG 삭제, 배너 '호치민 1군', 아웃트로"`처럼 한국어로 적으면 배속·앞뒤 컷·길거리 잡음 제거(`highpass+afftdn`)·밝기·모션 배너가 즉시 적용됩니다.
- **Ghost Editor식 NG 컷 & 안티팝 점프컷**: 대사 기준 1.0초 이상 공백과 단독 필러(`"어..."`, `"음..."`)·말더듬 재시작 구간을 자동 삭제하고, 컷 경계마다 `0.03초` 오디오 마이크로 페이드로 "틱!" 끊김 잡음을 제거합니다.
- **얼굴 정중앙 시네마 썸네일 자동 생성**: 베스트 표정 프레임의 실제 얼굴 좌표로 정중앙 크롭 + 유튜브 UI 안전영역 2줄 크기 대비 타이포(세로 `1080×1920` · 가로 `1280×720`)를 자동 생성합니다.
- **4트랙 간편 타임라인 편집 & 무료 에셋 허브**: 중간 자르기(Cut), 배속, 다중 효과음 + **무료 한글 폰트 5종(SIL OFL)** · **효과음 10종(CC0)** · **내 PC BGM 폴더 자동 랜덤 매칭(오토 덕킹)**
- **실시간 단어 강조 자막 4종 · 레이아웃 3종 · 프리셋 6종**: `도파민 쇼츠 정석`, `현지 일상 · 반응 쇼츠(주아체)` 등 기본 프리셋 + `.unicut-preset.json` 공유
- **도파민 쇼츠 연출**: **도입부 2초 후킹 배너**, **편집자 1인칭 드립 자막**, **피크 0.32초 임팩트 쉐이크 + 줌인**, **슬라이드 장소 배너 & 구독 아웃트로 모션**, **현지 감성 색보정(웜톤/야방)**, **-14 LUFS 음량 자동 맞춤**

#### 3. 편집자 · 스트리머 원클릭 워크플로우
- **원클릭 풀코스 (`auto_render`)**: 체크박스 하나로 **받기 → 음성 인식 → AI 재미 선별 → 상위 쇼츠 + 썸네일 완성**까지 자동 실행
- **Kick · SOOP(방송국 조회수 API · 멀티파트 완벽 지원) · YouTube 다운로드 & 폴더 감시**
- **Premiere Pro / DaVinci Resolve XML 내보내기**: 재인코딩 없이 0.1초 만에 원본 연결 + 컷 구간 + 마커가 포함된 타임라인 XML 및 `.srt` 자막 동시 저장

### 설치 및 실행
1. [최신 릴리스 페이지](https://github.com/hyeonjun-30/unicut/releases/latest)에서 `unicut_*_x64-setup.exe`를 내려받아 설치합니다.
2. 처음 실행하면 준비 화면에서 필요한 모듈과 `ffmpeg`를 자동으로 받습니다 (최초 1회, 3~10분).
3. 이후 새 버전이 나오면 앱 상단 바에서 버튼 하나로 자동 업데이트됩니다.

---

## English

**unicut** is a **100% local Windows desktop application** that automatically finds highlight moments in long livestreams or vlog VODs (3+ hours) and generates **vertical Shorts (1080×1920 with animated captions)**, **horizontal highlight compilations (1920×1080)**, and **Premiere Pro / DaVinci Resolve timeline XML** files.

- **No Cloud / No Subscription**: Your videos and transcripts never leave your PC.
- **Built for Low-Spec PCs, Scales Up Automatically**: Designed to run smoothly even on **GTX 1060 3GB / 8GB RAM**, while automatically unlocking larger Whisper models and faster hardware acceleration on higher-end GPUs (RTX 3060 / 4090, etc.).

### Key Features

#### 1. Multimodal Local AI Highlight Detection
- **Audio Excitement + Silero VAD**: Combines RMS loudness, Spectral Flux, Pitch rise, and streaming Silero VAD speech activity.
- **Audio Event AI (YAMNet ONNX)**: Boosts laughter, cheering, and applause moments while flagging copyright background music (BGM) segments.
- **Visual AI (YuNet · CLIP ViT-B/32 ONNX)**: Measures motion and visual semantic shifts (CLIP) while tracking faces for centered 9:16 crops.
- **AI Fun Judge & Local Vision LLM (Ollama `gemma3:4b`)**: Filters out Whisper hallucinations, dead air, and boring filler; scores real episodes and generates hook titles locally.
- **Auto Thumbnail Generator**: Picks the sharpest face frame, centers the crop on the actual face, and renders YouTube-safe 2-line typography thumbnails (`1080×1920` & `1280×720`).
- **Natural-Language Editing & Ghost-Style NG Cuts**: Edit via plain Korean commands (speed, trims, `highpass+afftdn` denoise, NG/filler removal, slide-in lower-third banners, subscribe outro) with `0.03s` audio anti-pop micro-fades on every jump-cut.
- **One-Click Full Pipeline & Multi-Platform Fetcher**: Supports Kick, SOOP (with native station view-count API & multipart fix), and YouTube URLs, with optional end-to-end auto-rendering.

#### 2. All-in-One Editing & Viral Shorts Studio
- **Simple 4-Track Timeline Editing**: Mid-clip **Cut**, **Speed (1.0x–1.5x)**, and **1-Click Timeline SFX Placement**
- **100% Royalty-Free Asset Hub**: **5 Korean Fonts (SIL OFL)** · **10 Built-in SFX (CC0)** · **4 Built-in BGM Loops (CC0 with auto-ducking)** with instant preview
- **4 Word-Level Highlight Caption Presets**: `Variety` (real-time word pop & keyword colors) · `Pop` (Hormozi-style bounce) · `Vlog` (clean dark box) · `Clean`
- **3 Horizontal-to-Vertical Layouts**: `Blurred Background + Full Frame` · `Full Vertical (Face Auto-Track)` · `Top Face Zoom + Bottom Full (Split)`
- **Shareable Style Presets (`.unicut-preset.json`)**: 4 built-in presets plus custom save, export, and import
- **Top Hook Title Banner & Local LLM Suggestions**: Auto-generates hook titles, with optional local **Ollama** integration for story-aware title suggestions.
- **Dynamic Editing Effects**: Auto **1.5s highlight hook intro**, Silero VAD **silence jump-cuts**, **peak pop zoom-in**, variety callout captions, and **color grading presets** (Warm / Night).
- **Audio Mastering**: Automatic **-14 LUFS** loudness normalization and **BGM auto-ducking** (`sidechaincompress`) that lowers music whenever someone speaks.

#### 3. Streamer & Editor Workflow
- **Premiere Pro / DaVinci Resolve XML Export**: Instant FCP7 XMEML v5 export linking original footage with cuts and annotated markers.
- **Multilingual Mixed-Speech Mode**: Supports Korean-only or auto-detected mixed-language streams (e.g., Korean + Vietnamese / English).
- **VOD Download & Folder Watcher**: Supports Kick / SOOP VOD URLs, automatic watch-folder analysis, fast keyboard review (`Y`/`N`/`[`/`]`/`V`), and simultaneous `.srt` export.

### Download & Install
1. Download `unicut_*_x64-setup.exe` from the [Latest Release](https://github.com/hyeonjun-30/unicut/releases/latest).
2. On first launch, unicut automatically downloads its Python runtime dependencies and `ffmpeg` (one-time setup, 3–10 minutes).
3. Future updates are delivered automatically via the in-app update bar.

---

### Project Structure / 폴더 구조
```text
unicut/
  app.py         로컬 화면 서버 (FastAPI, 127.0.0.1:5530)
  worker.py      작업 대기열 일꾼 (한 번에 하나씩 순차 처리)
  pipeline.py    분석 · 내보내기 단계 파이프라인 (중단 후 이어하기)
  hardware.py    PC 사양 감지 및 AI 등급(Tier 0~3) 자동 설정
  analyze.py     오디오 3종 · Silero VAD · 채팅 지연 추정 · MMR 선별
  audio_ai.py    YAMNet ONNX 오디오 이벤트 AI (웃음·환호·BGM·임베딩)
  vision_ai.py   YuNet ONNX 얼굴 자동 추적 및 화면 움직임 분석
  clip_ai.py     CLIP ViT-B/32 ONNX 시각 의미 임베딩 및 시각 MMR 다양성
  thumbnail.py   얼굴 정중앙 자동 크롭 · 안전영역 2줄 시네마 썸네일 생성기
  nl_edit.py     말로 시키는 한국어 AI 편집 명령 파서
  learner.py     로컬 개인화 학습 (가중치 · 컷 호흡 · 오디오/시각 취향 임베딩)
  llm.py         로컬 Ollama 비전 LLM 재미 심사위원 · 제목 · 컷 추천
  transcribe.py  faster-whisper 로컬 음성 인식 + 환각 필터 (한국어 / 다국어 혼용)
  captions.py    단어 타임스탬프 자막 · 교정 사전 · 자동 제목 · SRT
  render.py      쇼츠(4종 자막·안티팝 점프컷·NG삭제·2초 후킹·피크 쉐이크·모션 배너/아웃트로) · 하이라이트
  assets.py      무료 한글 폰트(SIL OFL) · SFX · BGM 에셋 허브
  presets.py     편집 스타일 프리셋 6종 저장 · JSON 공유
  sfx.py         저작권 무료 내장 효과음(10종) · BGM(4종) 합성기
  export_xml.py  Premiere Pro / DaVinci Resolve XMEML v5 내보내기
  fetcher.py     Kick / SOOP(조회수 API·멀티파트) / YouTube 다운로드 (yt-dlp)
  importers.py   채팅 · 후원 기록(CSV/JSON) 파서
  watcher.py     지정 폴더 새 영상 자동 감시
  web/           데스크톱 / 브라우저 UI
```

### 문서 / Docs
- 참고자료 (예상 이미지 · 작동 흐름도): [`docs/PREVIEW_AND_FLOW.md`](./docs/PREVIEW_AND_FLOW.md)
- 모의 테스트 · 예상 만족률 · 수익성 리포트: [`docs/REPORT.md`](./docs/REPORT.md)
- 사용 설명서: [`읽어주세요.txt`](./읽어주세요.txt)
- 배포 및 자동 업데이트 가이드: [`DESKTOP_RELEASE_GUIDE.md`](./DESKTOP_RELEASE_GUIDE.md)
- 아키텍처 설계: [`설계.md`](./설계.md)
