@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo   [!] 아직 설치가 안 됐습니다. 설치하기.bat 을 먼저 실행해주세요.
  pause
  exit /b 1
)
title unicut
.venv\Scripts\python.exe -m unicut
pause
