# unicut Windows `.exe` 배포 & 자동 업데이트

셀러킷(`D:\hw\seller-kit\DESKTOP_RELEASE_GUIDE.md`)과 같은 방식입니다. 내 PC 에 Rust·Visual Studio 를 깔지 않고,
GitHub 무료 서버(Actions)가 `.exe` 를 만들고, 설치된 PC 는 켤 때 새 버전을 확인합니다.

## 1회 설정

0. **배포 설정 파일 제자리에 넣기** — `scripts\github-release.yml` 을 `.github\workflows\release.yml` 로 복사합니다.
   (작업 도구가 `.github` 폴더에는 직접 쓸 수 없어서 이렇게 옮겨두었습니다)
   ```powershell
   mkdir .github\workflows
   copy scripts\github-release.yml .github\workflows\release.yml
   ```

1. 저장소 만들기 — https://github.com/new → 이름 **`unicut`**, Public
   (주소가 `hyeonjun-30/unicut` 이 아니면 `src-tauri/tauri.conf.json` 의 `endpoints` 를 고칩니다)
2. 서명 키 — **셀러킷 키를 같이 써도 됩니다** (`tauri.conf.json` 의 `pubkey` 가 셀러킷과 같은 값으로 들어가 있음)
   - 같이 쓸 때: `D:\hw\seller-kit\.tauri-signing.key` 내용을 아래 페이지에 `TAURI_SIGNING_PRIVATE_KEY` 로 등록
     https://github.com/hyeonjun-30/unicut/settings/secrets/actions
     (셀러킷 키에 비밀번호를 걸었으면 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` 도)
   - 따로 쓸 때: `npm install` → `npx tauri signer generate -w .tauri-signing.key` → 나온 공개키를 `pubkey` 에 붙여넣고, 비공개키를 위처럼 등록
   - **비공개키 파일은 절대 Git 에 올리지 않습니다** (`.gitignore` 의 `*.key`)

## 첫 배포

```powershell
cd D:\hw\unicut
git init
git add .
git commit -m "feat: unicut v0.4.0 첫 데스크톱 배포"
git branch -M main
git remote add origin https://github.com/hyeonjun-30/unicut.git
git push -u origin main
git tag v0.4.0
git push origin v0.4.0
```

5~10분 뒤 https://github.com/hyeonjun-30/unicut/releases 에 `unicut_0.4.0_x64-setup.exe` 와 `latest.json` 이 생깁니다.
진행 상황: https://github.com/hyeonjun-30/unicut/actions

받는 사람은 `setup.exe` 만 받아 설치하면 됩니다. 처음 켜면 "처음 한 번 준비하는 중" 화면에서
모듈·ffmpeg 를 받습니다 (3~10분). 처음 실행 때 Windows SmartScreen 파란 창이 뜨면 **추가 정보 → 실행**.

## 새 버전 보내기

```powershell
npm run set-version -- 0.4.1        # package.json · tauri.conf.json · Cargo.toml · unicut/__init__.py 를 한 번에
git add .
git commit -m "feat: v0.4.1 …"
git push origin main
git tag v0.4.1
git push origin v0.4.1
```

설치된 PC 에서 unicut 을 켜면 위쪽에 **"unicut 새 버전(v0.4.1)이 나왔습니다. [지금 업데이트]"** 가 뜹니다.
돌고 있는 작업이 있으면 한 번 묻고, 업데이트 뒤 다시 켜면 끝난 단계 다음부터 이어서 합니다.

## 설치 파일에 들어가는 것 / 안 들어가는 것

| 들어감 (업데이트마다 바뀜) | 안 들어감 (사용자 PC 에서 처음 한 번 받음) |
|---|---|
| 창 (Tauri), 준비 화면 `desktop/` | 파이썬 모듈 — 음성 인식, yt-dlp 등 (`requirements.txt`) |
| unicut 코드 `unicut/`, `setup_env.py` | NVIDIA 가속 라이브러리 (`requirements-nvidia.txt`) |
| 파이썬 실행기 (python-build-standalone 3.12) | ffmpeg (GyanD/codexffmpeg essentials) |

`requirements.txt` 를 바꾸면, 업데이트 뒤 처음 켤 때 준비 화면이 잠깐 떠서 바뀐 것만 다시 받습니다.
