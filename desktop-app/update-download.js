const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const { sameOriginUrl } = require("./server-security");

const MAX_UPDATE_BYTES = 512 * 1024 * 1024;

function safeInstallerFilename(value) {
  const name = path.basename(String(value || "YunyuShortvideoFactorySetup.exe")).replace(/[<>:"/\\|?*\x00-\x1f]/g, "_");
  return name.toLowerCase().endsWith(".exe") ? name : `${name}.exe`;
}

function sha256File(filePath) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash("sha256");
    const stream = fs.createReadStream(filePath);
    stream.on("data", (chunk) => hash.update(chunk));
    stream.on("error", reject);
    stream.on("end", () => resolve(hash.digest("hex").toUpperCase()));
  });
}

function emitProgress(emit, webContents, payload) {
  if (typeof emit === "function") emit(webContents, payload);
}

async function closeWriter(writer, destroy = false) {
  if (!writer || writer.destroyed || writer.closed) return;
  await new Promise((resolve) => {
    const done = () => {
      writer.removeListener("close", done);
      writer.removeListener("error", done);
      resolve();
    };
    writer.once("close", done);
    writer.once("error", done);
    if (destroy) writer.destroy();
    else writer.end(done);
  });
}

async function downloadInstaller(update, options = {}) {
  const {
    webContents = null,
    cacheDir,
    emit = null,
    fetchImpl = globalThis.fetch,
    maxBytes = MAX_UPDATE_BYTES,
    allowInsecureLocal = false,
  } = options;
  if (!cacheDir) throw new Error("Update cache directory is required");
  const url = sameOriginUrl(update.serverUrl, update.download_url, allowInsecureLocal);
  if (!url) throw new Error("Invalid update download URL");
  fs.mkdirSync(cacheDir, { recursive: true });
  const target = path.join(cacheDir, safeInstallerFilename(update.filename));
  if (fs.existsSync(target)) fs.unlinkSync(target);

  emitProgress(emit, webContents, { phase: "download", percent: 0, message: "Downloading update..." });
  const response = await fetchImpl(url, { redirect: "error" });
  if (!response.ok || !response.body) {
    throw new Error(`Update download failed: ${response.status}`);
  }

  const total = Number(response.headers.get("content-length") || 0);
  if (Number.isFinite(total) && total > maxBytes) {
    throw new Error("Update package exceeds the size limit");
  }

  const reader = response.body.getReader();
  const writer = fs.createWriteStream(target);
  let received = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const chunk = Buffer.from(value);
      received += chunk.length;
      if (received > maxBytes) {
        throw new Error("Update package exceeds the size limit");
      }
      await new Promise((resolve, reject) => {
        const cleanup = () => {
          writer.removeListener("error", onError);
          writer.removeListener("drain", onDrain);
        };
        const onError = (error) => {
          cleanup();
          reject(error);
        };
        const onDrain = () => {
          cleanup();
          resolve();
        };
        writer.once("error", onError);
        if (writer.write(chunk)) {
          cleanup();
          resolve();
        } else {
          writer.once("drain", onDrain);
        }
      });
      if (total > 0) {
        const percent = Math.round((received / total) * 100);
        emitProgress(emit, webContents, {
          phase: "download",
          percent: Math.min(99, percent),
          message: `Downloading update... ${percent}%`,
        });
      }
    }
  } catch (error) {
    try {
      if (typeof reader.cancel === "function") await reader.cancel();
    } catch {
      // Preserve the original download error.
    }
    await closeWriter(writer, true);
    try {
      if (fs.existsSync(target)) fs.unlinkSync(target);
    } catch {
      // Preserve the original download error.
    }
    throw error;
  }

  await closeWriter(writer);
  emitProgress(emit, webContents, { phase: "verify", percent: 100, message: "Download complete; verifying package..." });
  const expectedHash = String(update.sha256 || "").trim().toUpperCase();
  if (expectedHash) {
    const actualHash = await sha256File(target);
    if (actualHash !== expectedHash) {
      try {
        fs.unlinkSync(target);
      } catch {
        // The hash mismatch already blocks the update.
      }
      throw new Error("Update package verification failed");
    }
  }
  return target;
}

module.exports = { MAX_UPDATE_BYTES, downloadInstaller, safeInstallerFilename };
