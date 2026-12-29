// unicut 데스크톱 앱 — 창 하나 + 안에서 도는 파이썬 엔진
//
// 셀러킷과 같은 Tauri 구조입니다. 다른 점은 unicut 은 화면 뒤에서 파이썬(음성 인식·영상 처리)이
// 돌아야 한다는 것 하나입니다. 이 파일이 그 엔진을 켜고, 지켜보고, 끕니다.
//
//   1) 창이 뜨면 준비 화면(desktop/index.html)이 start_backend 를 부릅니다
//   2) 처음이면 setup_env.py 가 전용 파이썬 환경·모듈·ffmpeg 를 받습니다 (진행률을 화면에 보냄)
//   3) 엔진(python -m unicut)을 켜고, 127.0.0.1:5530 이 열리면 화면을 그쪽으로 넘깁니다
//   4) 창을 닫거나 업데이트를 설치하기 직전에 엔진을 끕니다 (파일이 잠겨 설치가 실패하지 않게)
//
// 데이터(프로젝트·모델·결과물)는 설치 폴더가 아니라 %LOCALAPPDATA%\kr.unicompany.unicut 에 둡니다.
// 그래서 업데이트로 설치 폴더가 바뀌어도 작업이 그대로 남습니다.

use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader, Read};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const PORT: u16 = 5530;
const BOOT_TIMEOUT: Duration = Duration::from_secs(120);

static BACKEND: OnceLock<Mutex<Option<Child>>> = OnceLock::new();

fn slot() -> &'static Mutex<Option<Child>> {
    BACKEND.get_or_init(|| Mutex::new(None))
}

/// 엔진 끄기 — 창 닫기, 업데이트 설치 직전, 앱 종료 때 부릅니다.
fn kill_backend() {
    if let Ok(mut g) = slot().lock() {
        if let Some(mut c) = g.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

fn port_open() -> bool {
    let addr: SocketAddr = ([127, 0, 0, 1], PORT).into();
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

#[derive(Clone, serde::Serialize)]
struct Progress {
    step: String,
    frac: f64,
    msg: String,
}

fn emit(app: &AppHandle, step: &str, frac: f64, msg: &str) {
    let _ = app.emit("unicut://progress", Progress { step: step.into(), frac, msg: msg.into() });
}

fn command(program: &Path) -> Command {
    #[allow(unused_mut)]
    let mut c = Command::new(program);
    #[cfg(windows)]
    c.creation_flags(CREATE_NO_WINDOW); // 검은 창이 번쩍이지 않게
    c
}

struct Dirs {
    app: PathBuf,    // 설치 폴더 안의 unicut 코드 (업데이트로 바뀜)
    python: PathBuf, // 설치 폴더 안의 파이썬 실행기 (첫 준비에만 씀)
    home: PathBuf,   // 사용자 데이터 (업데이트해도 남음)
}

fn dirs(app: &AppHandle) -> Result<Dirs, String> {
    let res = app.path().resource_dir().map_err(|e| format!("설치 폴더를 찾지 못했습니다: {e}"))?;
    let home = app.path().app_local_data_dir().map_err(|e| format!("데이터 폴더를 찾지 못했습니다: {e}"))?;
    fs::create_dir_all(home.join("logs")).map_err(|e| format!("데이터 폴더를 만들지 못했습니다: {e}"))?;
    let python = if cfg!(windows) {
        res.join("python").join("python.exe")
    } else {
        res.join("python").join("bin").join("python3")
    };
    Ok(Dirs { app: res.join("app"), python, home })
}

fn venv_python(home: &Path) -> PathBuf {
    if cfg!(windows) {
        home.join("venv").join("Scripts").join("python.exe")
    } else {
        home.join("venv").join("bin").join("python")
    }
}

/// 첫 실행 준비. setup_env.py 가 한 줄에 하나씩 JSON 으로 진행 상황을 알려줍니다.
/// 이미 준비돼 있으면 1초 안에 끝납니다 (요구사항이 바뀐 경우에만 다시 설치).
fn run_setup(app: &AppHandle, d: &Dirs) -> Result<(), String> {
    if !d.python.exists() {
        return Err(format!("파이썬 실행기가 없습니다: {}. 설치 파일을 다시 받아 설치해주세요.", d.python.display()));
    }
    let mut child = command(&d.python)
        .arg(d.app.join("setup_env.py"))
        .arg("--home")
        .arg(&d.home)
        .arg("--app")
        .arg(&d.app)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("준비 도우미를 실행하지 못했습니다: {e}"))?;

    let mut stderr = child.stderr.take();
    let err_reader = std::thread::spawn(move || {
        let mut s = String::new();
        if let Some(e) = stderr.as_mut() {
            let _ = e.read_to_string(&mut s);
        }
        s
    });

    let mut last_error = String::new();
    if let Some(out) = child.stdout.take() {
        for line in BufReader::new(out).lines().map_while(Result::ok) {
            let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) else { continue };
            if let Some(e) = v.get("error").and_then(|x| x.as_str()) {
                last_error = e.to_string();
            }
            emit(
                app,
                v.get("step").and_then(|x| x.as_str()).unwrap_or(""),
                v.get("frac").and_then(|x| x.as_f64()).unwrap_or(0.0),
                v.get("msg").and_then(|x| x.as_str()).unwrap_or(""),
            );
        }
    }
    let status = child.wait().map_err(|e| format!("준비 도우미가 비정상 종료했습니다: {e}"))?;
    let err_text = err_reader.join().unwrap_or_default();
    if !status.success() {
        let _ = fs::write(d.home.join("logs").join("setup-error.log"), &err_text);
        if !last_error.is_empty() {
            return Err(last_error);
        }
        let tail: String = err_text.chars().rev().take(400).collect::<String>().chars().rev().collect();
        return Err(format!("준비 중에 문제가 생겼습니다. {tail}"));
    }
    Ok(())
}

fn path_with_ffmpeg(home: &Path) -> String {
    let bin = home.join("ffmpeg").join("bin");
    let sep = if cfg!(windows) { ";" } else { ":" };
    match std::env::var("PATH") {
        Ok(p) => format!("{}{}{}", bin.display(), sep, p),
        Err(_) => bin.display().to_string(),
    }
}

fn boot(app: &AppHandle) -> Result<(), String> {
    if port_open() {
        // 이미 켜져 있음 (실행하기.bat 으로 켰거나, 창을 새로고침한 경우)
        emit(app, "ready", 1.0, "");
        return Ok(());
    }
    let d = dirs(app)?;
    run_setup(app, &d)?;

    emit(app, "start", 0.97, "unicut 켜는 중…");
    let log_path = d.home.join("logs").join("engine-console.log");
    let log = OpenOptions::new().create(true).append(true).open(&log_path)
        .or_else(|_| File::create(&log_path))
        .map_err(|e| format!("기록 파일을 만들지 못했습니다: {e}"))?;
    let log2 = log.try_clone().map_err(|e| e.to_string())?;

    let child = command(&venv_python(&d.home))
        .arg("-m")
        .arg("unicut")
        .current_dir(&d.app)
        .env("UNICUT_HOME", &d.home)
        .env("UNICUT_NO_BROWSER", "1")
        .env("PYTHONPATH", &d.app)
        .env("PYTHONDONTWRITEBYTECODE", "1") // 설치 폴더에 캐시를 쓰지 않게 (업데이트 때 잠기지 않게)
        .env("PYTHONUTF8", "1")
        .env("PATH", path_with_ffmpeg(&d.home))
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log2))
        .spawn()
        .map_err(|e| format!("엔진을 켜지 못했습니다: {e}"))?;
    *slot().lock().map_err(|_| "엔진 상태를 확인하지 못했습니다.".to_string())? = Some(child);

    let t0 = Instant::now();
    while t0.elapsed() < BOOT_TIMEOUT {
        if port_open() {
            emit(app, "ready", 1.0, "");
            return Ok(());
        }
        // 켜지다 죽었는지
        if let Ok(mut g) = slot().lock() {
            if let Some(c) = g.as_mut() {
                if let Ok(Some(st)) = c.try_wait() {
                    g.take();
                    return Err(format!(
                        "엔진이 켜지다 멈췄습니다 (코드 {st}). 아래 '기록 폴더 열기' 에서 engine-console.log 를 보여주세요."
                    ));
                }
            }
        }
        std::thread::sleep(Duration::from_millis(300));
    }
    Err("엔진이 2분 안에 켜지지 않았습니다. 백신 프로그램이 막고 있는지 확인해주세요.".into())
}

#[tauri::command]
fn start_backend(app: AppHandle) -> Result<(), String> {
    std::thread::spawn(move || {
        if let Err(e) = boot(&app) {
            let _ = app.emit("unicut://failed", e);
        }
    });
    Ok(())
}

#[tauri::command]
fn open_logs(app: AppHandle) -> Result<(), String> {
    let d = dirs(&app)?;
    let logs = d.home.join("logs");
    let opener = if cfg!(windows) { "explorer" } else { "xdg-open" };
    Command::new(opener).arg(&logs).spawn().map_err(|e| format!("폴더를 열지 못했습니다: {e}"))?;
    Ok(())
}

#[tauri::command]
fn reset_setup(app: AppHandle) -> Result<(), String> {
    // 준비가 꼬였을 때 — 받은 모듈만 지우고 다시 (프로젝트·결과물은 그대로)
    let d = dirs(&app)?;
    kill_backend();
    let venv = d.home.join("venv");
    if venv.exists() {
        fs::remove_dir_all(&venv).map_err(|e| format!("전용 환경을 지우지 못했습니다: {e}"))?;
    }
    Ok(())
}

/// 업데이트 설치 직전에 엔진을 끄는 장치.
/// 윈도우에서 업데이터는 설치 프로그램을 띄우기 직전에 cleanup_before_exit 를 부르고,
/// 그때 앱이 가진 자원(resources_table)을 전부 내려놓습니다. 여기에 이걸 하나 넣어두면
/// 내려놓을 때(Drop) 엔진이 같이 꺼집니다 — 엔진이 살아 있으면 설치가 파일 잠김으로 실패합니다.
struct EngineGuard;

impl tauri::Resource for EngineGuard {}

impl Drop for EngineGuard {
    fn drop(&mut self) {
        kill_backend();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // GitHub Releases 에서 새 버전을 확인·설치 (셀러킷과 같은 방식)
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .setup(|app| {
            app.resources_table().add(EngineGuard);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![start_backend, open_logs, reset_setup])
        .build(tauri::generate_context!())
        .expect("unicut 데스크톱 앱 실행 중 오류가 발생했습니다.")
        .run(|_app, event| {
            if let tauri::RunEvent::Exit = event {
                kill_backend();
            }
        });
}
