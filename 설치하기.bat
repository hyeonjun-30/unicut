@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   === unicut 설치 ===
echo.

rem ---------- 1. 파이썬 ----------
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo   [!] 파이썬이 없습니다.
  echo       https://www.python.org/downloads/windows/ 에서 3.11 이상을 받아 설치하세요.
  echo       설치 첫 화면에서 "Add python.exe to PATH" 에 꼭 체크하세요.
  echo.
  pause
  exit /b 1
)
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 (
  echo   [!] 파이썬이 너무 오래됐습니다. 3.10 이상이 필요합니다.
  echo       https://www.python.org/downloads/windows/
  pause
  exit /b 1
)

rem ---------- 2. 전용 파이썬 환경 ----------
if not exist ".venv\Scripts\python.exe" (
  echo   [1/4] 전용 환경 만드는 중...
  %PY% -m venv .venv
  if errorlevel 1 ( echo   [!] 전용 환경을 만들지 못했습니다. & pause & exit /b 1 )
)
set VPY=.venv\Scripts\python.exe

echo   [2/4] 필요한 모듈 설치 중... (처음엔 몇 분 걸립니다)
%VPY% -m pip install --upgrade pip >nul
%VPY% -m pip install -r requirements.txt
if errorlevel 1 ( echo   [!] 모듈 설치에 실패했습니다. 인터넷 연결을 확인해주세요. & pause & exit /b 1 )

rem ---------- 3. NVIDIA 그래픽카드면 음성 인식 가속 라이브러리 ----------
where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  echo   [3/4] NVIDIA 그래픽카드가 있어서 음성 인식 가속 라이브러리를 받습니다...
  %VPY% -m pip install -r requirements-nvidia.txt
  if errorlevel 1 echo   [i] 가속 라이브러리를 못 받았습니다. 음성 인식은 CPU 로 돌아갑니다.
) else (
  echo   [3/4] NVIDIA 그래픽카드가 없어서 음성 인식은 CPU 로 돌립니다.
)

rem ---------- 4. ffmpeg ----------
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo   [4/4] ffmpeg 가 없어서 설치합니다...
  where winget >nul 2>nul
  if errorlevel 1 (
    echo   [!] 자동 설치를 할 수 없습니다. 아래에서 ffmpeg 를 받아주세요.
    echo       https://www.gyan.dev/ffmpeg/builds/  ^(release full^)
    echo       압축을 풀고 bin 폴더를 PATH 에 넣은 뒤 이 파일을 다시 실행하세요.
    pause
    exit /b 1
  )
  winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
  echo.
  echo   [i] ffmpeg 를 설치했습니다. 이 창을 닫고 실행하기.bat 을 새로 여세요.
) else (
  echo   [4/4] ffmpeg 확인했습니다.
)

echo.
echo   [OK] 설치가 끝났습니다. 실행하기.bat 을 더블클릭하세요.
echo.
pause
