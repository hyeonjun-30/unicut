// 설치 파일에 넣을 것을 모읍니다 (tauri build 가 먼저 부름).
//   dist/                      준비 화면 (desktop/)
//   src-tauri/resources/app/    unicut 코드 + requirements + setup_env.py
//   src-tauri/resources/python/ 파이썬 실행기 (python-build-standalone, 처음 한 번 받아서 재사용)
//
// 파이썬 모듈(음성 인식 등)과 ffmpeg 는 설치 파일에 넣지 않습니다 — 업데이트할 때마다 수백 MB 를
// 다시 받지 않게, 사용자 PC 에서 처음 켤 때 한 번만 받습니다 (setup_env.py).
import { cpSync, existsSync, mkdirSync, rmSync, readdirSync, writeFileSync, createWriteStream } from "node:fs";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

const ROOT = process.cwd();
const RES = join(ROOT, "src-tauri", "resources");
const PY_MINOR = "3.12";

function fresh(dir) { rmSync(dir, { recursive: true, force: true }); mkdirSync(dir, { recursive: true }); }

// 1) 준비 화면
fresh(join(ROOT, "dist"));
cpSync(join(ROOT, "desktop"), join(ROOT, "dist"), { recursive: true });

// 2) unicut 코드 — 캐시·테스트 데이터는 빼고
const app = join(RES, "app");
fresh(app);
cpSync(join(ROOT, "unicut"), join(app, "unicut"), {
  recursive: true,
  filter: (src) => !src.includes("__pycache__") && !src.endsWith(".pyc"),
});
for (const f of ["requirements.txt", "requirements-nvidia.txt", "setup_env.py"]) cpSync(join(ROOT, f), join(app, f));
console.log("  unicut 코드 → src-tauri/resources/app");

// 3) 파이썬 실행기 (이미 있으면 그대로)
const py = join(RES, "python");
const pyExe = process.platform === "win32" ? join(py, "python.exe") : join(py, "bin", "python3");
if (existsSync(pyExe)) {
  console.log("  파이썬 실행기 이미 있음");
} else {
  const target = process.platform === "win32" ? "x86_64-pc-windows-msvc" : "x86_64-unknown-linux-gnu";
  const headers = { "User-Agent": "unicut-build", Accept: "application/vnd.github+json" };
  if (process.env.GITHUB_TOKEN) headers.Authorization = `Bearer ${process.env.GITHUB_TOKEN}`;
  const rel = await (await fetch("https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest", { headers })).json();
  const re = new RegExp(`^cpython-${PY_MINOR.replace(".", "\\.")}\\.\\d+\\+\\d+-${target}-install_only\\.tar\\.gz$`);
  const asset = (rel.assets || []).find((a) => re.test(a.name));
  if (!asset) { console.error("  [!] 파이썬 실행기 파일을 찾지 못했습니다:", rel.message || rel.tag_name); process.exit(1); }
  console.log("  파이썬 실행기 받는 중:", asset.name);
  mkdirSync(RES, { recursive: true });
  const tgz = join(RES, "python.tar.gz");
  const res = await fetch(asset.browser_download_url, { headers: { "User-Agent": "unicut-build" } });
  if (!res.ok) { console.error("  [!] 받기 실패", res.status); process.exit(1); }
  await pipeline(Readable.fromWeb(res.body), createWriteStream(tgz));
  rmSync(py, { recursive: true, force: true });
  execFileSync("tar", ["-xzf", tgz, "-C", RES], { stdio: "inherit" }); // 압축 안의 최상위 폴더 이름이 python 입니다
  rmSync(tgz, { force: true });
  // 설치 파일을 줄이려고 쓰지 않는 것 지우기 (테스트, tkinter 는 남김 — 파일 고르기 창에 씀)
  for (const junk of [join(py, "Lib", "test"), join(py, "lib", `python${PY_MINOR}`, "test")]) rmSync(junk, { recursive: true, force: true });
  console.log("  파이썬 실행기 준비됨");
}
writeFileSync(join(RES, ".gitkeep"), "");
console.log("  준비 끝 — 폴더:", readdirSync(RES).join(", "));
