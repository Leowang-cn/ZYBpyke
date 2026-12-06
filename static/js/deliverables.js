import { apiFetch, showToast } from "./api.js";

const single = document.querySelector("#deliverable-dialog");
const batch = document.querySelector("#batch-deliverable-dialog");
const step = document.querySelector("#batch-deliverable-step");
const choices = batch.querySelector("[data-task-choices]");
const choicesStatus = batch.querySelector("[data-choices-status]");
const batchSave = batch.querySelector('[type="submit"]');

let singleContext;
let batchContext;
let choicesRequest;
let loadingChoices = false;

function formatText(editor, command) {
    editor.focus();
    if (command !== "createLink") {
        document.execCommand(command);
        return;
    }
    const link = window.prompt("输入链接地址");
    if (!link) {
        return;
    }
    const url = URL.parse(link.trim());
    if (!url || !["http:", "https:", "mailto:"].includes(url.protocol)) {
        const error = editor.closest("form").querySelector(".form-error");
        error.textContent = "请输入有效的 HTTP、HTTPS 或邮件链接。";
        error.hidden = false;
        return;
    }
    clearError(editor.closest("dialog"));
    if (window.getSelection().isCollapsed) {
        const anchor = document.createElement("a");
        anchor.href = url.href;
        anchor.textContent = link.trim();
        document.execCommand("insertHTML", false, anchor.outerHTML);
    } else {
        document.execCommand("createLink", false, url.href);
    }
}

function initEditor(dialog) {
    const editor = dialog.querySelector("[contenteditable]");
    for (const button of dialog.querySelectorAll("[data-format]")) {
        button.addEventListener("mousedown", (event) => event.preventDefault());
        button.addEventListener("click", () => formatText(editor, button.dataset.format));
    }
    editor.addEventListener("paste", (event) => {
        event.preventDefault();
        document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
    });
    editor.addEventListener("drop", (event) => event.preventDefault());
    return editor;
}

const singleEditor = initEditor(single);
const batchEditor = initEditor(batch);

function clearError(dialog) {
    dialog.querySelector(".form-error").hidden = true;
}

function bindSave(dialog, onSave, refreshSaved) {
    const form = dialog.querySelector("form");
    const save = form.querySelector('[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");
    const errorMessage = form.querySelector(".form-error");
    const editor = form.querySelector("[contenteditable]");
    let saving = false;

    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (saving) {
            event.preventDefault();
        }
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (saving || save.disabled) {
            return;
        }
        clearError(dialog);
        saving = true;
        const content = editor.innerHTML;
        save.disabled = true;
        cancel.disabled = true;
        editor.contentEditable = "false";
        form.querySelectorAll("[data-format], input, select").forEach((control) => { control.disabled = true; });

        let result;
        try {
            result = await onSave(content, form);
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
        } finally {
            saving = false;
            save.disabled = false;
            cancel.disabled = false;
            editor.contentEditable = "true";
            form.querySelectorAll("[data-format], input, select").forEach((control) => { control.disabled = false; });
        }
        if (result) {
            dialog.close();
            refreshSaved(result);
        }
    });
}

export function openDeliverableEditor(task, saved) {
    singleContext = { id: task.id, saved };
    single.querySelector("[data-deliverable-target]").textContent = [task.course_title, task.segment_title, task.name].join(" · ");
    singleEditor.innerHTML = task.deliverable_html;
    clearError(single);
    single.showModal();
    singleEditor.focus();
}

bindSave(single, (content) => apiFetch("/api/tasks/" + singleContext.id, {
    method: "PATCH",
    body: { deliverable: content },
}), () => {
    showToast("交付物已保存。");
    singleContext.saved?.();
});

async function loadTasks(filters, isCurrent) {
    const tasks = [];
    let page = 1;
    while (true) {
        const query = new URLSearchParams({ ...filters, page });
        const result = await apiFetch("/api/tasks?" + query);
        if (!isCurrent()) {
            return [];
        }
        tasks.push(...result.tasks);
        if (!result.has_more) {
            return tasks;
        }
        page += 1;
    }
}

function batchCandidates(tasks) {
    return tasks.filter((task) => !task.is_temp && task.can_change_status);
}

function updateBatchSave() {
    batchSave.disabled = loadingChoices || choices.querySelectorAll("input:checked").length < 2;
}

async function loadChoices() {
    const request = Symbol();
    choicesRequest = request;
    const isCurrent = () => batch.open && choicesRequest === request;
    choices.replaceChildren();
    choicesStatus.textContent = "正在加载可编辑的段…";
    choicesStatus.hidden = false;
    loadingChoices = true;
    updateBatchSave();

    try {
        const tasks = batchCandidates(await loadTasks({ step_id: step.value }, isCurrent));
        if (!isCurrent()) {
            return;
        }
        const fragment = document.createDocumentFragment();
        for (const task of tasks) {
            const label = document.createElement("label");
            const input = document.createElement("input");
            input.type = "checkbox";
            input.name = "task_ids";
            input.value = task.id;
            label.append(input, task.course_title + " · " + task.segment_title);
            fragment.append(label);
        }
        choices.replaceChildren(fragment);
        choicesStatus.hidden = tasks.length >= 2;
        choicesStatus.textContent = "此环节需要至少两个可编辑的段。";
    } catch (error) {
        if (isCurrent()) {
            choicesStatus.textContent = error.message;
            const retry = document.createElement("button");
            retry.type = "button";
            retry.className = "text-button";
            retry.textContent = "重试";
            retry.addEventListener("click", loadChoices);
            choicesStatus.append(" ", retry);
        }
    } finally {
        if (isCurrent()) {
            loadingChoices = false;
            updateBatchSave();
        }
    }
}

async function loadSteps(context) {
    const isCurrent = () => batch.open && batchContext === context;
    try {
        const tasks = batchCandidates(await loadTasks({ course_id: context.courseId }, isCurrent));
        if (!isCurrent()) {
            return;
        }
        const names = new Map(tasks.map((task) => [task.step_id, task.name]));
        if (!names.size) {
            choicesStatus.textContent = "本课程暂无可编辑的环节。";
            return;
        }
        step.replaceChildren(...Array.from(names, ([id, name]) => new Option(name, id)));
        step.disabled = false;
        await loadChoices();
    } catch (error) {
        if (isCurrent()) {
            choicesStatus.textContent = error.message;
            const retry = document.createElement("button");
            retry.type = "button";
            retry.className = "text-button";
            retry.textContent = "重试";
            retry.addEventListener("click", () => loadSteps(context));
            choicesStatus.append(" ", retry);
        }
    }
}

export function openBatchDeliverableEditor(courseId, saved) {
    const context = { courseId, saved };
    batchContext = context;
    batch.querySelector("form").reset();
    choices.replaceChildren();
    choicesStatus.textContent = "正在加载课程环节…";
    choicesStatus.hidden = false;
    step.replaceChildren(new Option("选择环节", ""));
    step.disabled = true;
    batchEditor.replaceChildren();
    batchSave.disabled = true;
    clearError(batch);
    batch.showModal();
    loadSteps(context);
}

step.addEventListener("change", loadChoices);
choices.addEventListener("change", updateBatchSave);
bindSave(batch, (content, form) => apiFetch("/api/tasks/batch/deliverable", {
    method: "POST",
    body: {
        task_ids: Array.from(choices.querySelectorAll("input:checked"), (selected) => Number(selected.value)),
        mode: form.elements.mode.value,
        content,
    },
}), ({ updated }) => {
    showToast("已更新 " + updated + " 个任务的交付物。");
    batchContext.saved?.();
});
