// 버전을 한 번에 바꿉니다 — 네 군데가 어긋나면 업데이트가 안 뜨거나 계속 뜹니다.
//   npm run set-version -- 0.4.1
import { readFileSync, writeFileSync } from "node:fs";

const v = process.argv[2];
if (!/^\d+\.\d+\.\d+$/.test(v || "")) {
  console.error("  [!] 버전을 0.4.1 처럼 적어주세요.   npm run set-version -- 0.4.1");
  process.exit(1);
}
const edits = [
  ["package.json", /("version":\s*")[^"]+(")/],
  ["src-tauri/tauri.conf.json", /("version":\s*")[^"]+(")/],
  ["src-tauri/Cargo.toml", /^(version\s*=\s*")[^"]+(")/m],
  ["unicut/__init__.py", /(__version__\s*=\s*")[^"]+(")/],
];
for (const [file, re] of edits) {
  const before = readFileSync(file, "utf8");
  if (!re.test(before)) { console.error(`  [!] ${file} 에서 버전 줄을 찾지 못했습니다.`); process.exit(1); }
  writeFileSync(file, before.replace(re, `$1${v}$2`));
  console.log(`  ${file} → ${v}`);
}
console.log(`\n  다음: git commit → git tag v${v} → git push origin v${v}`);
