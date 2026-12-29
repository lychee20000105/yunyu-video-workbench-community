const { spawnSync } = require("child_process");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const STEPS = [
  "launch_packaged_electron_test.js",
  "verify_packaged_electron.js",
  "assert_packaged_electron_result.js",
];

function run(script, scale) {
  // Each scale must start without the previous scale's local backend. A
  // leftover LAN process can win the startup candidate race and make the
  // result look like a DPI regression while testing a different origin.
  if (script === "launch_packaged_electron_test.js") {
    const cleanup = spawnSync("powershell.exe", [
      "-NoProfile",
      "-Command",
      "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -like '*yunyu-shortvideo-factory*dist\\desktop-client*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
    ], { cwd: ROOT, stdio: "ignore" });
    if (cleanup.status !== 0) throw new Error(`Failed to clean packaged Electron before ${Number(scale) * 100}% scaling`);
  }
  const result = spawnSync(process.execPath, [path.join(__dirname, script)], {
    cwd: ROOT,
    env: { ...process.env, YUNYU_ELECTRON_SCALE: scale },
    stdio: "inherit",
  });
  if (result.status !== 0) {
    throw new Error(`${script} failed at ${Number(scale) * 100}% scaling`);
  }
}

for (const scale of ["1.25", "1.5", "2"]) {
  for (const script of STEPS) run(script, scale);
}

console.log(JSON.stringify({ ok: true, scales: ["125%", "150%", "200%"] }, null, 2));
