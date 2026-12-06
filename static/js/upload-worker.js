/* global hashwasm */
importScripts("../vendor/hash-wasm/sha256.umd.min.js");

const readSize = 8 * 1024 * 1024;

self.addEventListener("message", async ({ data: file }) => {
    try {
        const hash = await hashwasm.createSHA256();
        for (let offset = 0; offset < file.size; offset += readSize) {
            const end = Math.min(offset + readSize, file.size);
            const buffer = await file.slice(offset, end).arrayBuffer();
            hash.update(new Uint8Array(buffer));
            self.postMessage({ read: end });
        }
        self.postMessage({ sha256: hash.digest("hex") });
    } catch {
        self.postMessage({ error: "无法读取文件，请重新选择原文件。" });
    }
});
