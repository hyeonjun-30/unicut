"""폴더 위치. 프로그램 폴더 안에 모두 둡니다 (다른 곳을 더럽히지 않게)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 데이터를 둘 곳. 데스크톱 앱은 %LOCALAPPDATA%\kr.unicompany.unicut 을 넘겨줍니다 (업데이트해도 남게).
# 실행하기.bat 으로 켜면 프로그램 폴더 안. 테스트는 tests\_tmp.
HOME = Path(os.environ.get("UNICUT_HOME") or ROOT)
DATA_DIR = HOME / "data"          # DB, 작업 중간 파일
WORK_DIR = DATA_DIR / "work"      # 프로젝트마다 하위 폴더 (소리, 자막, 분석 결과)
LOG_DIR = HOME / "logs"
MODEL_DIR = Path(os.environ.get("UNICUT_MODEL_DIR") or HOME / "data" / "models")  # 음성 인식 모델 (처음 한 번 받음)
OUTPUT_DIR = HOME / "결과물"       # 기본 내보내기 위치 (프로젝트마다 바꿀 수 있음)
DOWNLOAD_DIR = HOME / "받은영상"   # 주소로 받은 다시보기 (설정에서 바꿀 수 있음)
WEB_DIR = Path(__file__).resolve().parent / "web"
DB_PATH = DATA_DIR / "unicut.db"

for d in (DATA_DIR, WORK_DIR, LOG_DIR, MODEL_DIR, OUTPUT_DIR, DOWNLOAD_DIR):
    d.mkdir(parents=True, exist_ok=True)
