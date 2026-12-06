import { apiFetch } from "./api.js";

const endpoint = "/api/attachments/multipart";
const partConcurrency = 3;

const drawer = document.querySelector("#upload-drawer");
const openButton = document.querySelector("#upload-open");
const closeButton = document.querySelector("#upload-close");
const count = document.querySelector("#upload-count");
const list = document.querySelector("#upload-list");
const status = document.querySelector("#upload-status");
const reload = document.querySelector("#upload-refresh");
const picker = document.querySelector("#upload-reselect");

const jobs = [];
const waitingForPart = [];
let occupiedPartSlots = 0;
let sessionLoadMessage = "";
let reselectJob;

function openDrawer() {
    drawer.hidden = false;
    openButton.setAttribute("aria-expanded", "true");
    closeButton.focus();
}

function closeDrawer() {
    drawer.hidden = true;
    openButton.setAttribute("aria-expanded", "false");
    openButton.focus();
}

openButton.addEventListener("click", openDrawer);
closeButton.addEventListener("click", closeDrawer);
drawer.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
        event.preventDefault();
        closeDrawer();
    }
});

function displaySize(size) {
    const units = ["B", "KiB", "MiB", "GiB"];
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit += 1;
    }
    return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(size) + " " + units[unit];
}

function ownerLabel(owner) {
    if (owner.label) {
        return owner.label;
    }
    const type = owner.owner_type === "course" ? "课程" : "任务";
    return type + " #" + owner.owner_id;
}

const phaseLabels = {
    waiting: "重选原文件后继续上传",
    hashing: "正在校验文件",
    starting: "正在建立上传会话",
    resuming: "正在读取已上传的分片",
    uploading: "正在上传",
    finalizing: "正在完成上传",
    completed: "上传完成",
    failed: "上传中断",
};

function refreshQueue() {
    const unfinished = jobs.filter((job) => job.phase !== "completed").length;
    count.textContent = unfinished;
    count.hidden = unfinished === 0;
    const message = sessionLoadMessage || (jobs.length ? "" : "暂无上传任务。");
    status.textContent = message;
    status.hidden = !message;
}

function renderProgress(job) {
    const hashing = job.phase === "hashing";
    const uploaded = job.savedBytes + Array.from(job.pendingBytes.values()).reduce((a, b) => a + b, 0);
    const bytes = hashing ? job.hashedBytes : uploaded;
    const percent = Math.floor(100 * Math.min(1, bytes / job.size));
    job.progress.value = percent;
    job.progressText.textContent = percent + "%";
}

function updatePhase(job, phase, error = "") {
    job.phase = phase;
    job.row.dataset.state = phase;
    job.phaseText.textContent = error ? phaseLabels[phase] + " · " + error : phaseLabels[phase];
    job.progressBox.hidden = !["hashing", "uploading", "finalizing"].includes(phase);
    job.reselect.hidden = !(job.sessionId && (phase === "waiting" || phase === "failed"));
    job.retry.hidden = !(phase === "failed" && job.file);
    job.retry.textContent = job.sessionId ? "重试未完成分片" : "重试上传";
    job.dismiss.hidden = !(phase === "completed" || (phase === "failed" && !job.sessionId));
    renderProgress(job);
    refreshQueue();
}

function addButton(parent, label, action) {
    const button = document.createElement("button");
    button.className = "text-button";
    button.type = "button";
    button.textContent = label;
    button.addEventListener("click", action);
    parent.append(button);
    return button;
}

function removeJob(job) {
    jobs.splice(jobs.indexOf(job), 1);
    job.row.remove();
    refreshQueue();
}

function chooseOriginalFile(job) {
    reselectJob = job;
    picker.value = "";
    picker.click();
}

function addJob(owner, filename, size, sessionId = null) {
    const row = document.createElement("li");
    row.className = "upload-entry";
    const name = document.createElement("strong");
    name.className = "upload-entry-name";
    name.textContent = filename;
    const details = document.createElement("p");
    details.className = "upload-entry-details";
    details.textContent = ownerLabel(owner) + " · " + displaySize(size);
    const phaseText = document.createElement("p");
    phaseText.className = "upload-entry-status";
    phaseText.setAttribute("role", "status");
    const progressBox = document.createElement("div");
    const progress = document.createElement("progress");
    progress.max = 100;
    progress.setAttribute("aria-label", filename + "的处理进度");
    const progressText = document.createElement("span");
    progressBox.append(progress, progressText);
    const actions = document.createElement("div");
    actions.className = "upload-entry-actions";

    const job = {
        owner, filename, size, sessionId, row, phaseText, progressBox, progress, progressText,
        hashedBytes: 0, savedBytes: 0, pendingBytes: new Map(),
    };
    job.retry = addButton(actions, "重试上传", () => runJob(job));
    job.retry.dataset.uploadRetry = "";
    job.reselect = addButton(actions, "重选原文件", () => chooseOriginalFile(job));
    job.reselect.dataset.uploadResume = "";
    job.dismiss = addButton(actions, "移出队列", () => removeJob(job));

    row.append(name, details, phaseText, progressBox, actions);
    list.prepend(row);
    jobs.push(job);
    updatePhase(job, sessionId ? "waiting" : "starting");
    if (sessionId) {
        row.dataset.sessionId = sessionId;
    }
    return job;
}

async function loadSessions() {
    sessionLoadMessage = "正在读取可恢复的上传会话…";
    reload.hidden = true;
    refreshQueue();
    try {
        const result = await apiFetch(endpoint);
        for (const session of result.sessions) {
            if (session.status === "active" && !jobs.some((job) => job.sessionId === session.session_id)) {
                addJob(session, session.filename, session.size, session.session_id);
            }
        }
        sessionLoadMessage = "";
    } catch (error) {
        sessionLoadMessage = error.message;
        reload.hidden = false;
    } finally {
        refreshQueue();
    }
}

reload.addEventListener("click", loadSessions);

function fingerprint(file, onProgress) {
    return new Promise((resolve, reject) => {
        const worker = new Worker(new URL("./upload-worker.js", import.meta.url));
        function fail(message) {
            worker.terminate();
            reject(new Error(message));
        }
        worker.addEventListener("error", () => fail("文件校验程序加载失败，请重试。"));
        worker.addEventListener("messageerror", () => fail("无法校验文件，请重试。"));
        worker.addEventListener("message", ({ data }) => {
            if (data.error) {
                fail(data.error);
            } else if (data.sha256) {
                worker.terminate();
                resolve(data.sha256);
            } else {
                onProgress(data.read);
            }
        });
        worker.postMessage(file);
    });
}

async function inPartSlot(upload) {
    if (occupiedPartSlots < partConcurrency) {
        occupiedPartSlots += 1;
    } else {
        await new Promise((resolve) => waitingForPart.push(resolve));
    }
    try {
        return await upload();
    } finally {
        const next = waitingForPart.shift();
        if (next) {
            next();
        } else {
            occupiedPartSlots -= 1;
        }
    }
}

function putPart(url, bytes, onProgress) {
    return new Promise((resolve, reject) => {
        const request = new XMLHttpRequest();
        request.open("PUT", url);
        request.upload.addEventListener("progress", (event) => onProgress(event.loaded));
        request.addEventListener("load", () => {
            if (request.status < 200 || request.status >= 300) {
                reject(new Error("对象存储返回 HTTP " + request.status + "。"));
            } else if (!request.getResponseHeader("ETag")) {
                reject(new Error("未读到分片 ETag，请检查 COS 的 CORS 配置。"));
            } else {
                resolve();
            }
        });
        request.addEventListener("error", () => reject(new Error("无法连接对象存储。")));
        request.addEventListener("abort", () => reject(new Error("上传已中断。")));
        request.send(bytes);
    });
}

function partLength(job, number) {
    return Math.min(job.partSize, job.size - (number - 1) * job.partSize);
}

async function uploadMissingParts(job, parts) {
    const received = new Set(parts.map((part) => part.number));
    const total = Math.ceil(job.size / job.partSize);
    const missing = [];
    job.savedBytes = 0;
    job.pendingBytes.clear();
    for (let number = 1; number <= total; number += 1) {
        if (received.has(number)) {
            job.savedBytes += partLength(job, number);
        } else {
            missing.push(number);
        }
    }
    updatePhase(job, "uploading");

    let cursor = 0;
    let failure;
    async function uploadNext() {
        while (!failure && cursor < missing.length) {
            const part = missing[cursor];
            cursor += 1;
            await inPartSlot(async () => {
                if (failure) {
                    return;
                }
                const offset = (part - 1) * job.partSize;
                const bytes = job.file.slice(offset, offset + partLength(job, part));
                try {
                    const { url } = await apiFetch(endpoint + "/" + job.sessionId + "/part?number=" + part);
                    await putPart(url, bytes, (loaded) => {
                        job.pendingBytes.set(part, Math.min(loaded, bytes.size));
                        renderProgress(job);
                    });
                    job.savedBytes += bytes.size;
                } catch (error) {
                    failure ??= new Error("第 " + part + " 个分片失败 · " + error.message);
                } finally {
                    job.pendingBytes.delete(part);
                    renderProgress(job);
                }
            });
        }
    }

    await Promise.all(Array.from({ length: Math.min(partConcurrency, missing.length) }, uploadNext));
    if (failure) {
        throw failure;
    }
}

function finishJob(job) {
    job.file = null;
    job.sha256 = null;
    updatePhase(job, "completed");
    const { owner_type, owner_id } = job.owner;
    document.dispatchEvent(new CustomEvent("attachment:uploaded", { detail: { owner_type, owner_id } }));
}

async function runJob(job) {
    try {
        if (!job.sha256) {
            job.hashedBytes = 0;
            updatePhase(job, "hashing");
            job.sha256 = await fingerprint(job.file, (bytes) => {
                job.hashedBytes = bytes;
                renderProgress(job);
            });
        }
        const identity = { size: job.file.size, sha256: job.sha256 };
        let session;
        if (job.sessionId) {
            updatePhase(job, "resuming");
            session = await apiFetch(endpoint + "/" + job.sessionId + "/resume", {
                method: "POST",
                body: identity,
            });
        } else {
            updatePhase(job, "starting");
            const { owner_type, owner_id } = job.owner;
            session = await apiFetch(endpoint, {
                method: "POST",
                body: { owner_type, owner_id, filename: job.filename, ...identity },
            });
            job.sessionId = session.session_id;
            job.row.dataset.sessionId = job.sessionId;
            const duplicate = jobs.find((entry) => entry !== job && entry.sessionId === job.sessionId);
            if (duplicate) {
                removeJob(duplicate);
            }
        }
        if (session.status !== "completed") {
            job.partSize = session.part_size;
            await uploadMissingParts(job, session.parts ?? []);
            updatePhase(job, "finalizing");
            await apiFetch(endpoint + "/" + job.sessionId + "/complete", { method: "POST", body: {} });
        }
        finishJob(job);
    } catch (error) {
        updatePhase(job, "failed", error.message);
    }
}

picker.addEventListener("change", () => {
    const job = reselectJob;
    const file = picker.files[0];
    reselectJob = undefined;
    picker.value = "";
    if (!job || !file) {
        return;
    }
    if (file.size !== job.size) {
        updatePhase(job, "failed", "文件大小与原文件不符，请重新选择。");
        return;
    }
    job.file = file;
    job.sha256 = null;
    runJob(job);
});

export async function getUploadLimit() {
    const result = await apiFetch(endpoint);
    return result.max_upload_bytes;
}

export function enqueueUpload(file, owner, maxUploadBytes) {
    if (!file.size || file.size > maxUploadBytes) {
        throw new Error("请选择不超过 " + displaySize(maxUploadBytes) + " 的非空文件。");
    }
    const job = addJob(owner, file.name, file.size);
    job.file = file;
    if (!document.querySelector("dialog[open]")) {
        openDrawer();
    }
    runJob(job);
}

loadSessions();
