"""이 PC 사양을 보고 어떻게 돌릴지 정합니다.

정하는 것
  - 영상 인코더 : NVIDIA(nvenc) → 인텔(qsv) → AMD(amf) → CPU(libx264) 순서로 "실제로 한 번 돌려보고" 되는 것
  - 음성 인식   : 그래픽카드 메모리(VRAM)·RAM 에 맞는 모델 크기와 계산 방식
  - 동시에 몇 개 : 렌더는 한 번에 하나 (그래픽카드를 나눠 쓰면 오히려 느려짐)

이름만 보고 짐작하지 않고, 짧게 실제로 돌려서 확인합니다.
결과는 data/hardware.json 에 저장해두고, 설정 화면의 "다시 확인" 으로만 새로 잽니다.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass, field

import psutil

from .aspects import UnicutError, log
from .paths import DATA_DIR

PROFILE_PATH = DATA_DIR / "hardware.json"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # 윈도우에서 검은 창이 번쩍이지 않게


@dataclass
class GPU:
    name: str
    vram_mb: int
    compute_cap: float  # 6.1 = GTX 10xx, 7.5 = RTX 20xx, 8.6 = RTX 30xx ...


@dataclass
class Profile:
    os: str
    cpu: str
    cores: int
    ram_gb: float
    gpus: list = field(default_factory=list)
    encoder: str = "libx264"
    encoder_label: str = "CPU"
    whisper_device: str = "cpu"
    whisper_model: str = "base"
    whisper_compute: str = "int8"
    ai_tier: int = 0
    ai_tier_label: str = "Tier 0 · 최소 (CPU 경량)"
    ai_features: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def run(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace", creationflags=NO_WINDOW)


def ffmpeg_path() -> str:
    p = shutil.which("ffmpeg")
    if not p:
        raise UnicutError("ffmpeg 를 찾지 못했습니다.",
                          "설치하기.bat 을 다시 실행하거나, https://www.gyan.dev/ffmpeg/builds/ 에서 받아 PATH 에 넣어주세요.")
    return p


def ffprobe_path() -> str:
    p = shutil.which("ffprobe")
    if not p:
        raise UnicutError("ffprobe 를 찾지 못했습니다.", "ffmpeg 를 설치하면 같이 들어옵니다. 설치하기.bat 을 다시 실행해주세요.")
    return p


def detect_nvidia() -> list[GPU]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        r = run(["nvidia-smi", "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"])
    except Exception as e:
        log.info("nvidia-smi 실패: %s", e)
        return []
    gpus = []
    for line in r.stdout.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            cc = float(parts[2]) if len(parts) > 2 and parts[2] not in ("", "[N/A]") else 0.0
        except ValueError:
            cc = 0.0
        try:
            gpus.append(GPU(parts[0], int(float(parts[1])), cc))
        except ValueError:
            continue
    return gpus


ENCODERS = [
    ("h264_nvenc", "NVIDIA 그래픽카드"),
    ("h264_qsv", "인텔 내장 그래픽"),
    ("h264_amf", "AMD 그래픽카드"),
    ("libx264", "CPU"),
]


def encoder_args(encoder: str, quality: str = "normal") -> list[str]:
    """인코더마다 비슷한 화질이 나오게 맞춘 옵션."""
    q = {"high": 19, "normal": 22, "fast": 25}.get(quality, 22)
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(q), "-b:v", "0"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-global_quality", str(q), "-preset", "medium"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2)]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(q)]


def try_encoder(encoder: str) -> bool:
    """1초짜리 검은 화면을 실제로 인코딩해봅니다. 드라이버가 없으면 여기서 실패합니다."""
    try:
        r = run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 "color=c=black:s=640x360:d=1:r=30", *encoder_args(encoder), "-pix_fmt", "yuv420p",
                 "-f", "null", "-"], timeout=30)
        return r.returncode == 0
    except Exception as e:
        log.info("인코더 시험 실패 %s: %s", encoder, e)
        return False


def add_cuda_dlls() -> None:
    """윈도우: pip 로 받은 NVIDIA 라이브러리(cuBLAS, cuDNN) 폴더를 DLL 찾는 곳에 넣습니다.
    설치하기.bat 이 NVIDIA 그래픽카드가 있을 때만 이 라이브러리를 받습니다."""
    import os
    import sys
    if os.name != "nt":
        return
    for base in sys.path:
        nv = os.path.join(base, "nvidia")
        if not os.path.isdir(nv):
            continue
        for sub in os.listdir(nv):
            b = os.path.join(nv, sub, "bin")
            if os.path.isdir(b):
                try:
                    os.add_dll_directory(b)
                    os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")
                except OSError:
                    log.info("DLL 폴더 추가 실패: %s", b)


def cuda_usable() -> tuple[bool, str]:
    """음성 인식(CTranslate2)이 그래픽카드를 쓸 수 있는지."""
    add_cuda_dlls()
    try:
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        if n > 0:
            return True, ""
        return False, "CUDA 장치를 찾지 못했습니다 (그래픽카드 드라이버를 최신으로 올리면 될 수 있습니다)."
    except Exception as e:
        return False, f"CUDA 를 불러오지 못했습니다: {e}"


def choose_whisper(p: Profile) -> None:
    """메모리에 맞는 음성 인식 모델 고르기.

    모델이 클수록 한국어를 잘 알아듣지만 느리고 메모리를 많이 씁니다.
      tiny < base < small < medium < large-v3
    GTX 10xx(연산 능력 6.x)는 float16 이 느려서 int8 로 돌립니다.
    """
    nv = [g for g in p.gpus if g.vram_mb > 0]
    ok, why = cuda_usable() if nv else (False, "")
    if nv and ok:
        g = max(nv, key=lambda x: x.vram_mb)
        p.whisper_device = "cuda"
        p.whisper_compute = "int8_float16" if g.compute_cap >= 7.0 else "int8"
        if g.vram_mb >= 10000:
            p.whisper_model = "large-v3"
        elif g.vram_mb >= 5000:
            p.whisper_model = "medium"
        elif g.vram_mb >= 2500:
            p.whisper_model = "small"
        else:
            p.whisper_model = "base"
        p.notes.append(f"음성 인식: {g.name} ({g.vram_mb // 1024}GB) 로 {p.whisper_model} 모델")
        return
    if nv and not ok:
        p.notes.append("NVIDIA 그래픽카드가 있지만 음성 인식에는 못 쓰고 CPU 로 돌립니다 — " + why)
    p.whisper_device = "cpu"
    p.whisper_compute = "int8"
    # 최악 환경에서도 품질을 최대한 뽑기 위해 RAM 12GB+ 는 small, 8GB 는 base 를 기본 선택
    if p.ram_gb >= 12 and p.cores >= 6:
        p.whisper_model = "small"
    elif p.ram_gb >= 7:
        p.whisper_model = "base"
    else:
        p.whisper_model = "tiny"
    p.notes.append(f"음성 인식: CPU {p.cores}코어 · RAM {p.ram_gb:.0f}GB 로 {p.whisper_model} 모델 (최대 품질 모드)")


def _gpu_vram_cc(gpus: list) -> tuple[int, float]:
    best_vram, best_cc = 0, 0.0
    for g in gpus or []:
        v = int(g.get("vram_mb", 0) if isinstance(g, dict) else getattr(g, "vram_mb", 0))
        cc = float(g.get("compute_cap", 0.0) if isinstance(g, dict) else getattr(g, "compute_cap", 0.0))
        if v > best_vram:
            best_vram, best_cc = v, cc
    return best_vram, best_cc


def assign_ai_tier(p: Profile) -> None:
    """PC 사양에 맞춰 최악(Tier 0)부터 최적(Tier 3)까지 AI 기능 계단을 자동으로 정합니다."""
    vram, cc = _gpu_vram_cc(p.gpus)
    has_cuda = p.whisper_device == "cuda" and vram > 0

    if has_cuda and vram >= 10000 and cc >= 7.0:
        p.ai_tier = 3
        p.ai_tier_label = "Tier 3 · 최적 (하이엔드 GPU)"
        p.ai_features = [
            "음향 3종(RMS·Flux·Pitch) + Silero VAD",
            "채팅 지연 자동 보정 + MMR 다양성 선택",
            "개인화 가중치·컷 호흡·임베딩 취향 학습",
            "YAMNet 오디오 이벤트 AI (웃음·환호·BGM 경고)",
            "YuNet 얼굴 자동 추적(9:16 크롭) + CLIP 시각 의미 AI",
            "방송 전체 고정밀 음성 인식 (large-v3)",
        ]
    elif has_cuda and vram >= 5000 and cc >= 7.0:
        p.ai_tier = 2
        p.ai_tier_label = "Tier 2 · 고급 (중급 GPU)"
        p.ai_features = [
            "음향 3종(RMS·Flux·Pitch) + Silero VAD",
            "채팅 지연 자동 보정 + MMR 다양성 선택",
            "개인화 가중치·컷 호흡·임베딩 취향 학습",
            "YAMNet 오디오 이벤트 AI (웃음·환호·BGM 경고)",
            "YuNet 얼굴 자동 추적(9:16 크롭) + CLIP 시각 의미 AI",
            "방송 전체 음성 인식 (medium)",
        ]
    elif (has_cuda and vram >= 2500) or (p.ram_gb >= 16 and p.cores >= 8):
        p.ai_tier = 1
        p.ai_tier_label = "Tier 1 · 표준 (저사양 GPU · 고성능 CPU)"
        p.ai_features = [
            "음향 3종(RMS·Flux·Pitch) + Silero VAD",
            "채팅 지연 자동 보정 + MMR 다양성 선택",
            "개인화 가중치·컷 호흡·임베딩 취향 학습",
            "YAMNet 오디오 이벤트 AI (후보 풀 웃음·환호·BGM 경고)",
            "YuNet 얼굴 자동 추적(9:16 크롭) + CLIP 시각 의미 AI",
            "후보 풀(2배) 정밀 음성 인식",
        ]
    else:
        p.ai_tier = 0
        p.ai_tier_label = "Tier 0 · 최대 성능 CPU 모드"
        p.ai_features = [
            "음향 3종(RMS·Flux·Pitch) + Silero VAD",
            "채팅 지연 자동 보정 + MMR 다양성 선택",
            "개인화 가중치·컷 호흡·임베딩 취향 학습",
            "YAMNet 오디오 이벤트 AI (웃음·환호·BGM 경고, CPU)",
            "YuNet 얼굴 자동 추적(9:16 크롭) + 화면 움직임 AI (CPU)",
            "후보 풀(2배) 정밀 음성 인식 (CPU beam=3)",
        ]


def detect() -> Profile:
    p = Profile(
        os=f"{platform.system()} {platform.release()}",
        cpu=platform.processor() or platform.machine(),
        cores=psutil.cpu_count(logical=True) or 1,
        ram_gb=round(psutil.virtual_memory().total / 1024 ** 3, 1),
        gpus=detect_nvidia(),
    )

    for enc, label in ENCODERS:
        if try_encoder(enc):
            p.encoder, p.encoder_label = enc, label
            break
    else:
        raise UnicutError("영상 인코더를 하나도 쓸 수 없습니다.", "ffmpeg 를 다시 설치해주세요 (설치하기.bat).")
    p.notes.append(f"영상 만들기: {p.encoder_label} ({p.encoder})")

    choose_whisper(p)
    p.gpus = [asdict(g) for g in p.gpus]
    assign_ai_tier(p)
    p.notes.append(f"AI 등급: {p.ai_tier_label}")
    save(p)
    log.info("사양 확인: %s", json.dumps(p.to_dict(), ensure_ascii=False))
    return p


def save(p: Profile) -> None:
    PROFILE_PATH.write_text(json.dumps(p.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def load() -> Profile:
    if PROFILE_PATH.exists():
        d = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        # 예전 버전의 hardware.json 도 안전하게 읽어 AI 등급을 보완합니다
        valid = {k: v for k, v in d.items() if k in Profile.__dataclass_fields__}
        p = Profile(**valid)
        if not p.ai_features:
            assign_ai_tier(p)
        return p
    return detect()


def override(changes: dict) -> Profile:
    """설정 화면에서 사용자가 직접 바꾼 값 (예: 모델을 한 단계 낮추기)."""
    p = load()
    allowed = {"encoder", "whisper_device", "whisper_model", "whisper_compute"}
    for k, v in changes.items():
        if k in allowed and v:
            setattr(p, k, v)
    p.encoder_label = dict(ENCODERS).get(p.encoder, p.encoder)
    assign_ai_tier(p)
    save(p)
    return p
