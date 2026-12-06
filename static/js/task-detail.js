import { apiFetch, showToast } from "./api.js";
import { openDeliverableEditor } from "./deliverables.js";
import { attachmentPanel } from "./attachments.js";
import { confirmTaskRollback, taskStatusLabels } from "./task-rollback.js";

export { taskStatusLabels };

const taskAttachments = attachmentPanel("task");

const dialog = document.querySelector("#task-detail-dialog");
const status = document.querySelector("#task-detail-status");
const data = document.querySelector("#task-detail-data");
const table = document.querySelector("#task-detail-capacity");
const capacityEmpty = document.querySelector("#task-detail-capacity-empty");
const reschedule = document.querySelector("#task-detail-reschedule");
const closeButton = document.querySelector("#task-detail-close");
const assignOpen = document.querySelector("#task-assign-open");
const assignForm = document.querySelector("#task-assign-form");
const hoursFormat = new Intl.NumberFormat("zh-CN", { maximumSignificantDigits: 6 });

const tempAdd = document.querySelector("#task-temp-add");
const tempEdit = document.querySelector("#task-temp-edit");
const deleteOpen = document.querySelector("#task-delete-open");
const deleteForm = document.querySelector("#task-delete-form");
const deliverable = document.querySelector("#task-detail-deliverable");
const deliverableContent = document.querySelector("#task-deliverable-content");
const deliverableEmpty = document.querySelector("#task-deliverable-empty");
const deliverableEdit = document.querySelector("#edit-task-deliverable");
const history = document.querySelector("#task-status-history");
const historyList = document.querySelector("#task-history-list");
const historyEmpty = document.querySelector("#task-history-empty");
const taskActions = [assignOpen, tempAdd, tempEdit, deleteOpen];

let activeRequest;
let currentTask;
let onTaskSaved;
let saving = false;

export function taskWarnings(task) {
    const warnings = [];
    if (task.overload) warnings.push("日超载");
    if (task.overlap) warnings.push("时段重叠");
    if (task.needs_reschedule) warnings.push("待重排");
    return warnings;
}

function renderCapacity(task, capacity) {
    const rows = table.tBodies[0];
    rows.replaceChildren();
    for (const day of capacity) {
        const tasksById = new Map(day.tasks.map((item) => [item.id, item]));
        const spans = tasksById.get(task.id)?.slices ?? [];
        const overlaps = new Set();
        for (const [first, second] of day.overlaps) {
            if (first === task.id) overlaps.add(second);
            if (second === task.id) overlaps.add(first);
        }
        const row = rows.insertRow();
        row.insertCell().textContent = day.date;
        row.insertCell().textContent = day.resource_name;
        const periods = row.insertCell();
        periods.className = "task-detail-periods";
        periods.textContent = spans.map(({ start, end }) => start.slice(11) + "–" + end.slice(11)).join("\n") || "—";
        row.insertCell().textContent = hoursFormat.format(day.load) + " / " + hoursFormat.format(day.capacity) + " 小时";

        const warnings = [];
        if (tasksById.has(task.id) && day.overload > 0) {
            warnings.push("超 " + hoursFormat.format(day.overload) + " 小时");
        }
        if (overlaps.size) {
            const names = Array.from(overlaps, (id) => {
                const conflict = tasksById.get(id);
                const context = [conflict.course_title, conflict.segment_title].filter(Boolean);
                return context.length ? [...context, conflict.name].join(" · ") : conflict.name + "（#" + id + "）";
            });
            warnings.push("时段重叠 · " + names.join("、"));
        }
        if (day.needs_reschedule_task_ids.includes(task.id)) {
            warnings.push("待重排");
        }
        const alerts = row.insertCell();
        if (warnings.length) {
            alerts.className = "task-detail-warning";
        }
        alerts.textContent = warnings.join("\n") || "—";
    }
    table.hidden = capacity.length === 0;
    capacityEmpty.hidden = capacity.length > 0;
    capacityEmpty.textContent = task.plan_start_at && task.plan_end_at
        ? "暂无资源占用。"
        : "任务尚未排期。";
}

function renderHistory(log) {
    historyEmpty.hidden = log.length > 0;
    historyList.replaceChildren(...log.map((entry) => {
        const item = document.createElement("li");
        const status = taskStatusLabels[entry.status] ?? entry.status;
        const parts = [entry.changed_at, entry.actor_name || "未知操作人", status];
        let detail;
        try {
            detail = entry.note ? JSON.parse(entry.note) : undefined;
        } catch {
            parts.push(entry.note);
        }
        if (detail?.from_status) {
            parts[2] = taskStatusLabels[detail.from_status] + " → " + status;
        }
        if (detail?.reason === "rework" || detail?.reason === "create_temp") {
            const reason = detail.reason === "rework" ? "返工" : "新增临时环节";
            parts.push(reason + " · " + detail.trigger_task_name);
        }
        item.textContent = parts.join(" · ");
        return item;
    }));
}

function showActions() {
    assignOpen.hidden = !currentTask?.can_assign;
    tempAdd.hidden = !currentTask?.can_add_temp;
    tempEdit.hidden = !currentTask?.can_edit_temp;
    deleteOpen.hidden = !currentTask?.can_delete;
}

function renderDetail({ task, capacity, needs_reschedule_dates, status_log }) {
    document.querySelector("#task-detail-target").textContent = [task.course_title, task.segment_title, task.name].join(" · ");
    document.querySelector("#task-detail-state").textContent = taskStatusLabels[task.status] ?? task.status;
    document.querySelector("#task-detail-plan").textContent = task.plan_start_at && task.plan_end_at
        ? task.plan_start_at + " 至 " + task.plan_end_at
        : "未排期";
    document.querySelector("#task-detail-duration").textContent = hoursFormat.format(task.duration_hours) + " 小时";
    document.querySelector("#task-detail-assignees").textContent = task.assignees.map(
        (item) => item.skill_name + " · " + item.resource_name
    ).join("\n") || "未指派";
    document.querySelector("#task-detail-room").textContent = task.room_name ||
        (task.needs_room ? "未指派" : "无需录制棚");
    reschedule.hidden = !needs_reschedule_dates.length;
    reschedule.textContent = "待重排 · " + needs_reschedule_dates.join("、");
    renderCapacity(task, capacity);
    const parent = document.querySelector("#task-detail-parent");
    parent.hidden = !task.is_temp;
    parent.textContent = task.is_temp ? "所属主环节 · " + task.parent_name : "";
    deliverable.hidden = !task.has_deliverable && !task.can_change_status;
    deliverableEdit.hidden = !task.can_change_status;
    deliverableEmpty.hidden = task.has_deliverable;
    deliverableContent.hidden = !task.has_deliverable;
    deliverableContent.innerHTML = task.deliverable_html;
    renderHistory(status_log);
    currentTask = task;
    taskAttachments.show(task.id, task.can_change_status, task.can_delete, task.name);
    showActions();
    status.hidden = true;
    data.hidden = false;
}

export async function openTaskDetail(id, refreshView) {
    const request = Symbol();
    activeRequest = request;
    onTaskSaved = refreshView;
    currentTask = undefined;
    taskAttachments.hide();
    data.hidden = true;
    status.hidden = false;
    status.textContent = "正在加载任务…";
    assignForm.hidden = true;
    deleteForm.hidden = true;
    if (!dialog.open) {
        history.open = false;
        deliverable.open = false;
        dialog.showModal();
    }
    try {
        const result = await apiFetch("/api/tasks/" + id);
        if (activeRequest === request && dialog.open) {
            renderDetail(result);
        }
    } catch (error) {
        if (activeRequest === request && dialog.open) {
            const retry = document.createElement("button");
            retry.className = "text-button";
            retry.type = "button";
            retry.textContent = "重试";
            retry.addEventListener("click", () => openTaskDetail(id, refreshView));
            status.replaceChildren(error.message + " ", retry);
        }
    }
}

deliverableEdit.addEventListener("click", () => {
    const taskId = currentTask.id;
    const refresh = onTaskSaved;
    openDeliverableEditor(currentTask, () => {
        openTaskDetail(taskId, refresh);
        refresh?.();
    });
});

closeButton.addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => taskAttachments.hide());

async function listResources() {
    const resources = [];
    let page = 1;
    let hasMore;
    do {
        const result = await apiFetch("/api/resources?page=" + page);
        resources.push(...result.resources);
        hasMore = result.has_more;
        page += 1;
    } while (hasMore);
    return resources;
}

function resourceField(name, labelText, choices, currentId, currentName) {
    const field = document.createElement("div");
    field.className = "field";
    const label = document.createElement("label");
    label.htmlFor = "task-assign-" + name;
    label.textContent = labelText;
    const select = document.createElement("select");
    select.id = label.htmlFor;
    select.name = name;
    select.add(new Option("未指派", ""));
    for (const resource of choices) {
        select.add(new Option(resource.name, resource.id));
    }
    if (currentId && !choices.some((resource) => resource.id === currentId)) {
        select.add(new Option((currentName || "当前资源") + "（当前指派）", currentId));
    }
    select.value = currentId ?? "";
    select.dataset.original = select.value;
    field.append(label, select);
    return field;
}

function renderAssignmentFields(container, task, resources, adding) {
    const people = resources.filter((item) => item.kind === "person" && item.active);
    const assignedBySkill = new Map(adding ? [] : task.assignees.map((item) => [item.skill_id, item]));
    const skills = [
        ...(task.primary_skill_id ? [[task.primary_skill_id, "主责 · " + task.primary_skill_name]] : []),
        ...task.participant_skill_ids.map((id, index) => [id, "参与 · " + task.participant_skill_names[index]]),
    ];
    for (const [id, label] of skills) {
        const current = assignedBySkill.get(id);
        const choices = people.filter((person) => person.skill_ids.includes(id));
        const field = resourceField("skill-" + id, label, choices, current?.resource_id, current?.resource_name);
        field.querySelector("select").dataset.skillId = id;
        container.append(field);
    }
    if (adding || task.is_temp || task.needs_room || task.room_id) {
        const rooms = resources.filter((item) => item.kind === "equipment" && item.active);
        container.append(resourceField(
            "room", "录制棚", rooms, adding ? null : task.room_id, task.room_name
        ));
    }
}

function assignmentChanges(fields) {
    const changes = {};
    const assignees = [];
    for (const select of fields.querySelectorAll("select")) {
        if (select.value === select.dataset.original) {
            continue;
        }
        const resourceId = select.value ? Number(select.value) : null;
        if (select.name === "room") {
            changes.room_id = resourceId;
        } else {
            assignees.push({ skill_id: Number(select.dataset.skillId), resource_id: resourceId });
        }
    }
    if (assignees.length > 0) {
        changes.assignees = assignees;
    }
    return changes;
}

const fields = document.querySelector("#task-assign-fields");
const resourceStatus = document.querySelector("#task-assign-status");
const assignmentError = document.querySelector("#task-assign-error");
const assignmentCancel = document.querySelector("#task-assign-cancel");
const assignmentSave = document.querySelector("#task-assign-save");
const tempFields = document.querySelector("#task-temp-fields");
const tempName = document.querySelector("#task-temp-name");
const tempDuration = document.querySelector("#task-temp-duration");
const editorTitles = {
    assign: "指派资源",
    add: "新增临时环节",
    edit: "编辑临时环节",
};

let editorRequest;
let editorMode;
let resourcesReady = false;

async function showEditor(mode) {
    const request = Symbol();
    editorRequest = request;
    const task = currentTask;
    const adding = mode === "add";
    editorMode = mode;
    resourcesReady = false;
    taskActions.forEach((button) => { button.hidden = true; });
    document.querySelector("#task-assign-legend").textContent = editorTitles[mode];
    tempFields.hidden = mode === "assign";
    tempName.disabled = mode === "assign";
    tempDuration.disabled = mode === "assign";
    tempName.value = adding ? "临时环节" : task.name;
    tempDuration.value = adding ? 0 : task.duration_hours;
    assignForm.hidden = false;
    assignmentSave.disabled = true;
    assignmentError.hidden = true;
    fields.replaceChildren();
    resourceStatus.hidden = false;
    resourceStatus.textContent = "正在加载可指派资源…";
    try {
        const resources = await listResources();
        if (editorRequest === request && dialog.open && currentTask === task) {
            renderAssignmentFields(fields, task, resources, adding);
            resourcesReady = true;
            resourceStatus.hidden = fields.childElementCount > 0;
            if (!resourceStatus.hidden) {
                resourceStatus.textContent = "该环节暂无可配置的工种或录制棚。";
            }
            assignmentSave.disabled = mode === "assign";
            if (mode === "assign") {
                fields.querySelector("select")?.focus();
            } else {
                tempName.focus();
            }
        }
    } catch (error) {
        if (editorRequest === request && dialog.open && currentTask === task) {
            resourceStatus.textContent = error.message;
        }
    }
}

assignOpen.addEventListener("click", () => showEditor("assign"));
tempAdd.addEventListener("click", () => showEditor("add"));
tempEdit.addEventListener("click", () => showEditor("edit"));
assignmentCancel.addEventListener("click", () => {
    editorRequest = undefined;
    assignForm.hidden = true;
    showActions();
    ({assign: assignOpen, add: tempAdd, edit: tempEdit})[editorMode].focus();
});
fields.addEventListener("change", () => {
    assignmentSave.disabled = !resourcesReady ||
        (editorMode === "assign" && Object.keys(assignmentChanges(fields)).length === 0);
});
dialog.addEventListener("cancel", (event) => {
    if (saving) {
        event.preventDefault();
    }
});

function setSaving(value) {
    saving = value;
    closeButton.disabled = value;
    assignmentCancel.disabled = value;
    assignmentSave.disabled = value;
    deleteForm.querySelectorAll("button").forEach((button) => { button.disabled = value; });
    fields.querySelectorAll("select").forEach((select) => { select.disabled = value; });
    tempName.disabled = value || editorMode === "assign";
    tempDuration.disabled = value || editorMode === "assign";
}

async function submitTemporaryTask(task, body, target) {
    const path = "/api/tasks/" + task.id + "/temp";
    const confirm = () => confirmTaskRollback({
        path, body, title: "新增临时环节", target, confirmLabel: "确认新增",
    });
    if (task.status === "done") {
        return confirm();
    }
    try {
        return await apiFetch(path, { method: "POST", body });
    } catch (error) {
        if (error.status === 409 && error.data?.requires_confirmation) {
            return confirm();
        }
        throw error;
    }
}

assignForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (saving || assignmentSave.disabled) {
        return;
    }
    const body = assignmentChanges(fields);
    if (editorMode !== "assign") {
        body.name = tempName.value.trim();
        body.duration_hours = tempDuration.valueAsNumber;
    }
    setSaving(true);
    assignmentError.hidden = true;
    const task = currentTask;
    const refresh = onTaskSaved;
    try {
        const result = editorMode === "add"
            ? await submitTemporaryTask(task, body, document.querySelector("#task-detail-target").textContent)
            : await apiFetch("/api/tasks/" + task.id, { method: "PATCH", body });
        if (result) {
            showToast(editorMode === "add" ? "临时环节已新增。" : "任务已保存。");
            openTaskDetail(result.task.id, refresh);
            refresh?.();
        }
    } catch (error) {
        assignmentError.textContent = error.message;
        assignmentError.hidden = false;
    } finally {
        setSaving(false);
        if (assignForm.hidden) {
            closeButton.focus();
        }
    }
});

deleteOpen.addEventListener("click", () => {
    taskActions.forEach((button) => { button.hidden = true; });
    deleteForm.querySelector(".form-error").hidden = true;
    deleteForm.hidden = false;
    deleteForm.querySelector("[data-cancel]").focus();
});
deleteForm.querySelector("[data-cancel]").addEventListener("click", () => {
    deleteForm.hidden = true;
    showActions();
    deleteOpen.focus();
});
deleteForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (saving) {
        return;
    }
    setSaving(true);
    const errorMessage = deleteForm.querySelector(".form-error");
    errorMessage.hidden = true;
    try {
        await apiFetch("/api/tasks/" + currentTask.id, { method: "DELETE" });
        dialog.close();
        onTaskSaved?.();
        showToast("任务已删除。");
    } catch (error) {
        errorMessage.textContent = error.message;
        errorMessage.hidden = false;
    } finally {
        setSaving(false);
    }
});
