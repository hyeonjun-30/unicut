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
- **비주얼 AI (YuNet ONNX)**: 화면 움직임을 측정하고, 가로 영상을 세로 쇼츠로 자를 때 인물/캠 얼굴 위치를 자동으로 찾아 중앙에 맞춥니다.
- **채팅·후원 연동 & 지연 자동 보정**: 채팅 기록과 후원 정산 CSV를 함께 넣으면 시청자 반응 지연 시간을 자동으로 계산해 진짜 터진 장면을 찾습니다.
- **MMR 다양성 & 완전 자동 개인화 학습**: 비슷한 장면만 몰리지 않게 골고루 선별하며, `넣기/빼기`와 구간 조절이 쌓일수록 내 취향(가중치·컷 호흡·소리 분위기)을 자동으로 학습합니다.

#### 2. 올인원 간편 편집 · 쇼츠 연출 스튜디오
- **4트랙 간편 타임라인 편집**: 후보 구간 안 **중간 자르기(Cut)**, **배속(1.0x~1.5x)**, **타임라인 원하는 위치에 효과음 꽂기**
- **100% 상업용 무료 에셋 허브**: **무료 한글 폰트 5종(SIL OFL)** · **무료 효과음 10종(CC0)** · **무료 내장 BGM 4종(CC0 · 오토 덕킹)** 미리듣기 및 1클릭 적용
- **실시간 단어 강조 자막 4프리셋**: `예능(실시간 단어 팝업)` · `도파민 팝(호르모지 스타일)` · `감성 브이로그` · `심플`
- **가로→세로 레이아웃 3종**: `흐린 배경 + 가로 풀화면` · `꽉 찬 세로(얼굴 자동 추적)` · `위 얼굴 줌 + 아래 전체(2분할)`
- **스타일 프리셋 공유 (`.unicut-preset.json`)**: 추천 기본 프리셋 4종 원클릭 적용 + 내 편집 스타일 저장 및 JSON 파일 공유
- **상단 후킹 제목 띠 & AI 제목 추천**: 자동 제목 생성 및 로컬 **Ollama LLM** 연동 시 기승전결 기반 제목 3개 추천 (Ollama 미설치 시에도 기본 추천 동작)
- **편집 연출 옵션**: 맨 앞 **1.5초 하이라이트 훅**, Silero VAD **무음 자동 점프컷**, **피크 팝 줌인**, **괄호 추임새 자막**, **현지 감성 색보정(웜톤/야방)**
- **사운드 연출**: 유튜브 표준 음량(**-14 LUFS**) 자동 맞춤, **무료 BGM 오토 덕킹**(말할 때만 BGM 볼륨 자동 감소)

#### 3. 편집자 · 스트리머 워크플로우
- **Premiere Pro / DaVinci Resolve XML 내보내기**: 재인코딩 없이 0.1초 만에 원본 연결 + 컷 구간 + 마커가 포함된 타임라인 XML 저장
- **방송 언어 선택**: 한국어 전용 / **한국어 + 외국어(베트남어·영어 등) 혼용** 자동 감지
- **다시보기 받기 & 폴더 감시**: Kick / SOOP 다시보기 주소 지원, 지정 폴더 새 영상 자동 분석, 키보드 단축키 검수(`Y`/`N`/`[`/`]`/`V`), `.srt` 자막 동시 저장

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
- **Visual AI (YuNet ONNX)**: Measures visual motion and automatically tracks the speaker's face to center 9:16 vertical crops (`crop_x`).
- **Chat & Donation Sync with Auto Lag Alignment**: Aligns viewer chat spikes and donation logs using cross-correlation to pinpoint the exact trigger moment.
- **MMR Diversity & Automatic Personalization**: Uses Maximal Marginal Relevance for diverse clip selection and automatically learns your preferences (signal weights, cut pacing, and audio taste embeddings) from your pick/skip and trim history.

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
  learner.py     로컬 개인화 학습 (가중치 · 컷 호흡 · 취향 임베딩)
  llm.py         선택형 로컬 Ollama LLM 제목·기승전결 추천
  transcribe.py  faster-whisper 로컬 음성 인식 (한국어 / 다국어 혼용)
  captions.py    단어 타임스탬프 자막 · 교정 사전 · 자동 제목 · SRT
  render.py      쇼츠(4종 자막·3종 레이아웃·중간 자르기·배속·다중 SFX·BGM 덕킹) · 하이라이트
  assets.py      무료 한글 폰트(SIL OFL) · SFX · BGM 에셋 허브
  presets.py     편집 스타일 프리셋 저장 · JSON 공유
  sfx.py         저작권 무료 내장 효과음(10종) · BGM(4종) 합성기
  export_xml.py  Premiere Pro / DaVinci Resolve XMEML v5 내보내기
  fetcher.py     Kick / SOOP 다시보기 다운로드 (yt-dlp)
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
