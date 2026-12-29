const fs = require("fs");
const net = require("net");
const path = require("path");
const { spawn } = require("child_process");
const asar = require("@electron/asar");

const ROOT = path.resolve(__dirname, "..");
const EXPECTED_VERSION = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).version;
const EXECUTABLE = process.env.YUNYU_ELECTRON_EXE
  || path.join(ROOT, "dist", "desktop-client", "win-unpacked", "YunyuShortvideoFactory.exe");
const BASE_URL = process.env.YUNYU_BASE_URL || "http://127.0.0.1:8877";
const SCALE = String(process.env.YUNYU_ELECTRON_SCALE || "").trim();
const SCALE_SUFFIX = SCALE ? `-${SCALE.replace(/[^0-9.]/g, "")}` : "";
const TEST_ROOT = path.join(ROOT, "tmp", `verify_packaged_electron${SCALE_SUFFIX}`);

async function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

async function run() {
  if (!fs.existsSync(EXECUTABLE)) throw new Error(`Packaged executable missing: ${EXECUTABLE}`);
  fs.rmSync(TEST_ROOT, { recursive: true, force: true });
  fs.mkdirSync(TEST_ROOT, { recursive: true });

  const appAsar = path.join(path.dirname(EXECUTABLE), "resources", "app.asar");
  const embeddedPackage = JSON.parse(asar.extractFile(appAsar, "package.json").toString("utf8"));
  if (embeddedPackage.version !== EXPECTED_VERSION) throw new Error(`Wrong packaged version: ${embeddedPackage.version}; expected ${EXPECTED_VERSION}`);

  const port = await freePort();
  const launchArgs = [
    `--remote-debugging-port=${port}`,
  ];
  if (SCALE) launchArgs.push(`--force-device-scale-factor=${SCALE}`);
  const child = spawn(EXECUTABLE, launchArgs, {
    cwd: path.dirname(EXECUTABLE),
    detached: true,
    env: {
      ...process.env,
      YUNYU_ELECTRON_TEST: "1",
      YUNYU_ELECTRON_TEST_USER_DATA: path.join(TEST_ROOT, "profile"),
      YUNYU_SERVER_URL: BASE_URL,
      YUNYU_DESKTOP_SERVER_URL: BASE_URL,
    },
    stdio: "ignore",
    windowsHide: false,
  });
  child.unref();
  fs.writeFileSync(path.join(TEST_ROOT, "launch.json"), JSON.stringify({
    executable: EXECUTABLE,
    version: embeddedPackage.version,
    scale: SCALE || "system",
    port,
    pid: child.pid,
  }, null, 2), "utf8");
  fs.writeFileSync(path.join(TEST_ROOT, "result.json"), JSON.stringify({ ok: false, step: "launched" }, null, 2), "utf8");
}

run().catch((error) => {
  console.error(error);
  process.exit(1);
});
