import { apiFetch, showToast } from "./api.js";
import { enqueueUpload, getUploadLimit } from "./upload.js";

const createdAt = new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "Asia/Shanghai",
});

function fileSize(bytes) {
    const units = ["B", "KB", "MB", "GB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit += 1;
    }
    return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(value) + " " + units[unit];
}

function action(label, callback, danger = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = danger ? "text-button danger-text" : "text-button";
    button.textContent = label;
    button.addEventListener("click", callback);
    return button;
}

export function attachmentPanel(scope) {
    const root = document.querySelector("#" + scope + "-attachments");
    const write = root.querySelector("[data-write]");
    const status = root.querySelector("[data-attachment-status]");
    const list = root.querySelector("[data-attachment-list]");
    const pages = root.querySelector("[data-attachment-pagination]");
    const previous = pages.querySelector("[data-previous]");
    const next = pages.querySelector("[data-next]");
    const pageNumber = pages.querySelector("[data-page-number]");
    const linkForm = root.querySelector("[data-link-form]");
    const files = root.querySelector("[data-upload-files]");
    const addLink = root.querySelector("[data-link-open]");
    const linkCancel = root.querySelector("[data-link-cancel]");
    const linkSubmit = linkForm.querySelector('button[type="submit"]');
    const linkError = linkForm.querySelector(".form-error");

    let owner;
    let page = 1;
    let request;
    let confirmDeletion;

    function showStatus(text, retry) {
        status.hidden = !text;
        status.textContent = text;
        if (retry) {
            status.append(" ", action("重试", retry));
        }
    }

    function renderRow(record) {
        const row = document.createElement("li");
        const summary = document.createElement("div");
        summary.className = "attachment-record";
        const link = document.createElement("a");
        link.textContent = record.name;
        if (record.kind === "file") {
            link.href = "/api/attachments/" + record.id + "/download";
        } else {
            try {
                const url = new URL(record.url);
                if (["https:", "http:"].includes(url.protocol)) {
                    link.href = url.href;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                }
            } catch {
                // Older records may contain a URL the browser no longer accepts.
            }
        }
        const meta = document.createElement("small");
        const type = record.kind === "file" ? fileSize(record.size_bytes) : "外链";
        meta.textContent = [
            type, record.uploader_name, createdAt.format(new Date(record.created_at * 1000)),
        ].filter(Boolean).join(" · ");
        summary.append(link, meta);
        row.append(summary);

        if (owner.canDelete) {
            const buttons = document.createElement("div");
            buttons.className = "attachment-actions";
            const showConfirmation = () => {
                confirmDeletion?.();
                const cancel = action("取消", () => {
                    buttons.replaceChildren(remove);
                    confirmDeletion = undefined;
                    remove.focus();
                });
                const confirm = action("确认删除", async () => {
                    const selected = owner;
                    confirm.disabled = true;
                    cancel.disabled = true;
                    showStatus("");
                    try {
                        await apiFetch("/api/attachments/" + record.id, { method: "DELETE" });
                        showToast("附件已删除。");
                        if (owner === selected) {
                            await load();
                        }
                    } catch (error) {
                        if (owner === selected) {
                            showStatus(error.message);
                            confirm.disabled = false;
                            cancel.disabled = false;
                        }
                    }
                }, true);
                const prompt = document.createElement("span");
                prompt.textContent = "删除此附件？";
                buttons.replaceChildren(prompt, cancel, confirm);
                confirmDeletion = () => { buttons.replaceChildren(remove); };
                cancel.focus();
            };
            const remove = action("删除", showConfirmation, true);
            buttons.append(remove);
            row.append(buttons);
        }
        return row;
    }

    async function load() {
        if (!owner) return;
        const current = Symbol();
        request = current;
        const query = new URLSearchParams({ owner_type: scope, owner_id: owner.id, page });
        list.replaceChildren();
        confirmDeletion = undefined;
        pages.hidden = true;
        showStatus("正在加载附件…");
        try {
            const result = await apiFetch("/api/attachments?" + query);
            if (current !== request) return;
            if (page > 1 && !result.attachments.length) {
                page -= 1;
                return load();
            }
            list.replaceChildren(...result.attachments.map(renderRow));
            pages.hidden = page === 1 && !result.has_more;
            pageNumber.textContent = "第 " + page + " 页";
            previous.disabled = page === 1;
            next.disabled = !result.has_more;
            showStatus(result.attachments.length ? "" : "暂无附件。");
        } catch (error) {
            if (current === request) {
                showStatus(error.message, load);
            }
        }
    }

    function show(id, canWrite, canDelete, label) {
        owner = { id: Number(id), canDelete, label };
        page = 1;
        linkForm.reset();
        linkForm.hidden = true;
        linkError.hidden = true;
        addLink.disabled = false;
        linkSubmit.disabled = false;
        linkCancel.disabled = false;
        write.hidden = !canWrite;
        root.hidden = false;
        load();
    }

    function hide() {
        owner = undefined;
        request = undefined;
        root.hidden = true;
    }

    previous.addEventListener("click", () => { page -= 1; load(); });
    next.addEventListener("click", () => { page += 1; load(); });
    addLink.addEventListener("click", () => {
        addLink.disabled = true;
        linkForm.hidden = false;
        linkForm.elements.name.focus();
    });
    linkCancel.addEventListener("click", () => {
        linkForm.hidden = true;
        linkForm.reset();
        linkError.hidden = true;
        addLink.disabled = false;
        addLink.focus();
    });
    linkForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!owner || linkSubmit.disabled) return;
        const selected = owner;
        const { name, url } = linkForm.elements;
        const body = { owner_type: scope, owner_id: owner.id, name: name.value, url: url.value };
        linkSubmit.disabled = true;
        linkCancel.disabled = true;
        linkError.hidden = true;
        try {
            await apiFetch("/api/attachments/link", { method: "POST", body });
            showToast("外链已添加。");
            if (owner === selected) {
                linkForm.hidden = true;
                linkForm.reset();
                addLink.disabled = false;
                page = 1;
                await load();
            }
        } catch (error) {
            if (owner === selected) {
                linkError.textContent = error.message;
                linkError.hidden = false;
            }
        } finally {
            if (owner === selected) {
                linkSubmit.disabled = false;
                linkCancel.disabled = false;
            }
        }
    });
    files.addEventListener("change", async () => {
        const selected = owner;
        const selection = Array.from(files.files);
        files.value = "";
        if (!selected || !selection.length) {
            return;
        }
        let limit;
        try {
            limit = await getUploadLimit();
        } catch (error) {
            showToast(error.message);
            return;
        }
        const destination = { owner_type: scope, owner_id: selected.id, label: selected.label };
        for (const file of selection) {
            try {
                enqueueUpload(file, destination, limit);
            } catch (error) {
                showToast(error.message);
            }
        }
    });
    document.addEventListener("attachment:uploaded", (event) => {
        const attachment = event.detail;
        if (attachment.owner_type === scope && String(attachment.owner_id) === String(owner?.id)) {
            page = 1;
            load();
        }
    });

    return { show, hide };
}
