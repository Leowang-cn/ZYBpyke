import { apiFetch } from "./api.js";
export const taskStatusLabels = {
    pending: "未开始",
    in_progress: "进行中",
    blocked: "阻塞",
    done: "已完成",
};

const dialog = document.querySelector("#task-rollback-dialog");
const form = dialog.querySelector("form");
const heading = document.querySelector("#task-rollback-title");
const context = document.querySelector("#task-rollback-target");
const description = document.querySelector("#task-rollback-description");
const items = document.querySelector("#task-rollback-items");
const errorMessage = form.querySelector(".form-error");
const confirm = form.querySelector("[data-confirm]");
const cancel = form.querySelector("[data-cancel]");

let operationInProgress = false;

function renderPreview({ affected_tasks: affected }) {
    description.textContent = affected.length
        ? "确认后，以下后继任务将回到「未开始」。"
        : "本次操作没有需要回退的后继任务。";
    items.replaceChildren(...affected.map((task) => {
        const item = document.createElement("li");
        const type = task.is_temp ? "（临时）" : "";
        item.textContent = task.name + type + " · " + taskStatusLabels[task.status] + " → 未开始";
        return item;
    }));
    items.hidden = affected.length === 0;
}

export async function confirmTaskRollback({ path, body, title, target, confirmLabel = "确认" }) {
    if (operationInProgress) {
        return;
    }
    operationInProgress = true;
    async function loadPreview() {
        const preview = await apiFetch(path, { method: "POST", body: { ...body, preview: true } });
        if (!preview.confirmation_token) {
            throw new Error("任务状态已变化，请刷新后重试。");
        }
        return preview;
    }
    try {
        const preview = await loadPreview();
        heading.textContent = title;
        context.textContent = target;
        confirm.textContent = confirmLabel;
        confirm.disabled = false;
        cancel.disabled = false;
        errorMessage.hidden = true;
        renderPreview(preview);
        return await new Promise((resolve, reject) => {
            let confirmationToken = preview.confirmation_token;
            let result;
            let failure;

            function preventCancelWhileSaving(event) {
                if (confirm.disabled) {
                    event.preventDefault();
                }
            }

            function close() {
                dialog.close();
            }

            async function submit(event) {
                event.preventDefault();
                confirm.disabled = true;
                cancel.disabled = true;
                errorMessage.hidden = true;
                try {
                    result = await apiFetch(path, {
                        method: "POST",
                        body: { ...body, confirmation_token: confirmationToken },
                    });
                    close();
                } catch (error) {
                    if (error.status !== 409 || !error.data?.requires_confirmation) {
                        failure = error;
                        close();
                        return;
                    }

                    try {
                        const current = await loadPreview();
                        confirmationToken = current.confirmation_token;
                        renderPreview(current);
                        errorMessage.textContent = error.message;
                        errorMessage.hidden = false;
                    } catch (previewError) {
                        failure = previewError;
                        close();
                    }
                } finally {
                    confirm.disabled = false;
                    cancel.disabled = false;
                }
            }

            dialog.addEventListener("close", () => {
                form.removeEventListener("submit", submit);
                dialog.removeEventListener("cancel", preventCancelWhileSaving);
                cancel.removeEventListener("click", close);
                if (failure) {
                    reject(failure);
                } else {
                    resolve(result);
                }
            }, { once: true });
            form.addEventListener("submit", submit);
            dialog.addEventListener("cancel", preventCancelWhileSaving);
            cancel.addEventListener("click", close);
            dialog.showModal();
        });
    } finally {
        operationInProgress = false;
    }
}
