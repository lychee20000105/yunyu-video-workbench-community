const assert = require("assert");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { MAX_UPDATE_BYTES, downloadInstaller } = require("../desktop-app/update-download");

function responseFor(chunks, contentLength = "") {
  let index = 0;
  let cancelled = false;
  return {
    ok: true,
    status: 200,
    headers: { get: (name) => (name.toLowerCase() === "content-length" ? contentLength : null) },
    body: {
      getReader() {
        return {
          async read() {
            if (index >= chunks.length) return { done: true, value: undefined };
            return { done: false, value: chunks[index++] };
          },
          async cancel() {
            cancelled = true;
          },
        };
      },
    },
    wasCancelled: () => cancelled,
  };
}

async function main() {
  assert.equal(MAX_UPDATE_BYTES, 512 * 1024 * 1024);
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "yunyu-update-limit-"));
  try {
    const cacheDir = path.join(root, "cache");
    const valid = responseFor([Buffer.from("installer")], "8");
    const hash = crypto.createHash("sha256").update("installer").digest("hex").toUpperCase();
    const validPath = await downloadInstaller(
      { serverUrl: "http://127.0.0.1:8877", download_url: "/api/update.exe", filename: "valid.exe", sha256: hash },
      { cacheDir, fetchImpl: async () => valid, allowInsecureLocal: true },
    );
    assert.equal(fs.readFileSync(validPath, "utf8"), "installer");

    const headerTooLarge = responseFor([], String(MAX_UPDATE_BYTES + 1));
    await assert.rejects(
      downloadInstaller(
        { serverUrl: "http://127.0.0.1:8877", download_url: "/api/large.exe", filename: "header.exe" },
        { cacheDir, fetchImpl: async () => headerTooLarge, allowInsecureLocal: true },
      ),
      /size limit/,
    );
    assert.equal(fs.existsSync(path.join(cacheDir, "header.exe")), false);

    const streamedTooLarge = responseFor([Buffer.from("1234"), Buffer.from("5678")]);
    await assert.rejects(
      downloadInstaller(
        { serverUrl: "http://127.0.0.1:8877", download_url: "/api/stream.exe", filename: "stream.exe" },
        { cacheDir, fetchImpl: async () => streamedTooLarge, maxBytes: 5, allowInsecureLocal: true },
      ),
      /size limit/,
    );
    assert.equal(streamedTooLarge.wasCancelled(), true);
    assert.equal(fs.existsSync(path.join(cacheDir, "stream.exe")), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
  console.log("Electron update limit verification passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
