# unicut

방송 다시보기 영상에서 재미있는 구간을 찾아 **세로 쇼츠(자막 포함)** 와 **가로 하이라이트 모음** 을 만드는 PC 프로그램입니다.
우니컴퍼니 생태계의 서비스이고, 스트리머가 각자 PC 에 깔아 씁니다.

- **이어받는 사람(AI 포함)** : [`인수인계.md`](./인수인계.md) 부터
- 처음 쓰는 법 : [`읽어주세요.txt`](./읽어주세요.txt)
- 배포·업데이트 : [`DESKTOP_RELEASE_GUIDE.md`](./DESKTOP_RELEASE_GUIDE.md)
- 설계        : [`설계.md`](./설계.md)
- AI 작업 규칙 : [`AGENTS.md`](./AGENTS.md)

```
unicut/
  app.py         화면 서버 (127.0.0.1:5530)
  worker.py      작업 대기열 일꾼 — 한 번에 하나
  pipeline.py    분석 · 내보내기 단계 (끝난 단계는 건너뜀)
  hardware.py    이 PC 사양 → 인코더 · 음성 인식 모델
  analyze.py     소리 · 말 · 채팅 · 후원 신호 → 하이라이트 구간
  transcribe.py  말 → 글자 (faster-whisper)
  render.py      쇼츠 · 하이라이트 만들기, 자막
  importers.py   채팅 · 후원 기록 파일 읽기
  media.py       ffmpeg 부르기
  aspects.py     공통: 로그 · 재시도 · 오류 번역
  db.py          SQLite (프로젝트 · 대기열 · 후보 · 결과물)
  web/           화면
tests/test_engine.py   가짜 방송으로 처음부터 끝까지 시험
설치하기.bat · 실행하기.bat
```
