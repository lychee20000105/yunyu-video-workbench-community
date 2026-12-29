const fs = require("fs");
const path = require("path");

const scale = String(process.env.YUNYU_ELECTRON_SCALE || "").trim();
const suffix = scale ? `-${scale.replace(/[^0-9.]/g, "")}` : "";
const resultPath = path.resolve(__dirname, "..", "tmp", `verify_packaged_electron${suffix}`, "result.json");
if (!fs.existsSync(resultPath)) throw new Error(`Packaged Electron result missing: ${resultPath}`);

const result = JSON.parse(fs.readFileSync(resultPath, "utf8"));
if (!result.ok) throw new Error(`Packaged Electron verification incomplete: ${JSON.stringify(result, null, 2)}`);
if (!fs.existsSync(result.screenshot)) throw new Error(`Packaged Electron screenshot missing: ${result.screenshot}`);

console.log(JSON.stringify(result, null, 2));
