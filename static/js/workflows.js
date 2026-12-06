import { apiFetch, showToast } from "./api.js";

const list = document.querySelector("#workflow-list");
const listStatus = document.querySelector("#workflow-list-status");
const pagination = document.querySelector("#workflow-pagination");
const previous = pagination.querySelector("[data-prev]");
const next = pagination.querySelector("[data-next]");
const detail = document.querySelector("#workflow-detail");
const detailStatus = document.querySelector("#workflow-detail-status");
const workflowName = document.querySelector("#workflow-name");
const workflowLock = document.querySelector("#workflow-lock");
const actions = document.querySelector("#workflow-actions");
const stepActions = document.querySelector("#workflow-step-actions");
const stepTable = document.querySelector("#workflow-steps");
const createWorkflow = document.querySelector("#create-workflow");
const renameWorkflow = document.querySelector("#rename-workflow");
const createStep = document.querySelector("#create-workflow-step");
const workflowDialog = document.querySelector("#workflow-dialog");
const stepDialog = document.querySelector("#workflow-step-dialog");
const deleteDialog = document.querySelector("#delete-workflow-step-dialog");

let page = 1;
let listRequest;
let detailRequest;
let selectedId;
let skillsRequest;

function loadSkills() {
    if (!skillsRequest) {
        skillsRequest = apiFetch("/api/skills")
            .then(({ skills }) => skills)
            .catch((error) => {
                skillsRequest = undefined;
                throw error;
            });
    }
    return skillsRequest;
}

function actionButton(label, description, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "text-button";
    button.textContent = label;
    button.setAttribute("aria-label", description);
    button.addEventListener("click", onClick);
    return button;
}

function displayError(element, error, retry) {
    element.hidden = false;
    element.textContent = error.message + " ";
    element.append(actionButton("重试", "重试加载工作流", retry));
}

function updateSelectedButton() {
    for (const button of list.querySelectorAll("button")) {
        if (Number(button.dataset.workflowId) === selectedId) {
            button.setAttribute("aria-current", "true");
        } else {
            button.removeAttribute("aria-current");
        }
    }
}

function updateWorkflowButton(button, workflow) {
    button.textContent = workflow.name;
    if (workflow.locked) {
        const badge = document.createElement("span");
        badge.className = "workflow-lock";
        badge.textContent = "已锁定";
        button.setAttribute("aria-label", workflow.name + "，已锁定");
        button.append(badge);
    } else {
        button.setAttribute("aria-label", workflow.name);
    }
}

async function loadWorkflows(number = page, preferredId = selectedId) {
    const request = Symbol();
    listRequest = request;
    listStatus.hidden = false;
    listStatus.textContent = "正在加载工作流…";
    list.replaceChildren();
    pagination.hidden = true;
    detail.hidden = true;

    try {
        const result = await apiFetch("/api/workflows?page=" + number);
        if (listRequest !== request) {
            return;
        }
        page = result.page;
        pagination.hidden = page <= 1 && !result.has_more;
        pagination.querySelector("[data-page-summary]").textContent = "第 " + page + " 页";
        previous.disabled = page <= 1;
        next.disabled = !result.has_more;
        listStatus.textContent = "暂时没有工作流。";
        listStatus.hidden = result.workflows.length > 0;
        for (const workflow of result.workflows) {
            const item = document.createElement("li");
            const button = actionButton(workflow.name, workflow.name, () => {
                loadWorkflow(workflow.id);
            });
            button.dataset.workflowId = workflow.id;
            updateWorkflowButton(button, workflow);
            item.append(button);
            list.append(item);
        }
        const workflowId = preferredId ?? result.workflows[0]?.id;
        if (workflowId !== undefined) {
            loadWorkflow(workflowId);
        }
    } catch (error) {
        if (listRequest === request) {
            displayError(listStatus, error, () => loadWorkflows(number, preferredId));
        }
    }
}

async function loadWorkflow(id) {
    const request = Symbol();
    detailRequest = request;
    selectedId = id;
    updateSelectedButton();
    detail.hidden = false;
    workflowName.textContent = "环节";
    workflowLock.hidden = true;
    if (actions) {
        actions.hidden = true;
    }
    stepTable.hidden = true;
    detailStatus.hidden = false;
    detailStatus.textContent = "正在加载环节…";
    try {
        const [{ workflow }, skills] = await Promise.all([
            apiFetch("/api/workflows/" + id),
            loadSkills(),
        ]);
        if (detailRequest === request) {
            const button = list.querySelector('[aria-current="true"]');
            if (button) {
                updateWorkflowButton(button, workflow);
            }
            renderWorkflow(workflow, skills);
        }
    } catch (error) {
        if (detailRequest === request) {
            displayError(detailStatus, error, () => loadWorkflow(id));
        }
    }
}

function renderWorkflow(workflow, skills) {
    const canEdit = Boolean(actions) && !workflow.locked;
    workflowName.textContent = workflow.name;
    workflowLock.hidden = !workflow.locked;
    if (actions) {
        actions.hidden = !canEdit;
        stepActions.hidden = !canEdit;
    }

    const skillNames = new Map(skills.map((skill) => [skill.id, skill.name]));
    const rows = stepTable.tBodies[0];
    rows.replaceChildren();
    for (const step of workflow.steps) {
        const row = rows.insertRow();
        const participants = step.participant_skill_ids.map((id) => skillNames.get(id));
        const fields = [
            step.sort,
            step.name,
            skillNames.get(step.primary_skill_id) ?? "—",
            participants.filter(Boolean).join("、") || "—",
            step.duration_hours + " 小时",
            step.needs_room ? "是" : "否",
        ];
        for (const value of fields) {
            row.insertCell().textContent = value;
        }
        if (canEdit) {
            const cell = row.insertCell();
            cell.className = "directory-actions";
            cell.append(
                actionButton("编辑", "编辑环节 " + step.name, () => openStep(workflow, skills, step)),
                actionButton("删除", "删除环节 " + step.name, () => openDelete(workflow, step)),
            );
        }
    }
    stepTable.hidden = workflow.steps.length === 0;
    detailStatus.textContent = "暂时没有环节。";
    detailStatus.hidden = workflow.steps.length > 0;
    if (canEdit) {
        renameWorkflow.onclick = () => openWorkflow(workflow);
        createStep.onclick = () => openStep(workflow, skills);
    }
}

function openDialog(dialog, workflowId, stepId = "") {
    const form = dialog.querySelector("form");
    form.reset();
    form.dataset.workflowId = workflowId;
    form.dataset.stepId = stepId;
    form.querySelector(".form-error").hidden = true;
    return form;
}

function bindDialog(dialog, submit, success) {
    const form = dialog.querySelector("form");
    const submitButton = form.querySelector('[type="submit"]');
    const cancelButton = form.querySelector("[data-cancel]");
    const errorMessage = form.querySelector(".form-error");
    cancelButton.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (submitButton.disabled) {
            event.preventDefault();
        }
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submitButton.disabled) {
            return;
        }
        submitButton.disabled = true;
        cancelButton.disabled = true;
        errorMessage.hidden = true;

        const { workflowId, stepId } = form.dataset;
        let response;
        try {
            response = await submit(new FormData(form), workflowId, stepId);
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
            if (workflowId === String(selectedId)) {
                loadWorkflow(selectedId);
            }
            return;
        } finally {
            submitButton.disabled = false;
            cancelButton.disabled = false;
        }
        dialog.close();
        success(response, workflowId);
    });
}

function openWorkflow(workflow = null) {
    const form = openDialog(workflowDialog, workflow?.id ?? "");
    form.querySelector("h2").textContent = workflow ? "修改工作流名称" : "新建工作流";
    form.elements.name.value = workflow?.name ?? "";
    workflowDialog.showModal();
}

function openStep(workflow, skills, step = null) {
    const form = openDialog(stepDialog, workflow.id, step?.id);
    form.querySelector("h2").textContent = step ? "编辑环节" : "新增环节";
    form.elements.name.value = step?.name ?? "";
    const lastStep = workflow.steps.at(-1);
    form.elements.sort.value = step?.sort ?? (lastStep ? lastStep.sort + 10 : 10);
    form.elements.duration_hours.value = step?.duration_hours ?? 1;
    form.elements.needs_room.checked = step?.needs_room ?? false;

    const primarySelect = form.elements.primary_skill_id;
    primarySelect.replaceChildren(new Option("选择主责工种", ""));
    const participants = form.querySelector("#workflow-step-participants");
    participants.replaceChildren();
    for (const skill of skills) {
        primarySelect.add(new Option(skill.name, skill.id));
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.name = "participant_skill_ids";
        checkbox.value = skill.id;
        checkbox.checked = step?.participant_skill_ids.includes(skill.id) ?? false;
        const label = document.createElement("label");
        label.className = "check-field";
        label.append(checkbox, " " + skill.name);
        participants.append(label);
    }
    primarySelect.value = step?.primary_skill_id ?? "";
    syncParticipantOptions();
    stepDialog.showModal();
}

function syncParticipantOptions() {
    const form = stepDialog.querySelector("form");
    const primaryId = form.elements.primary_skill_id.value;
    for (const checkbox of form.querySelectorAll('[name="participant_skill_ids"]')) {
        checkbox.disabled = checkbox.value === primaryId;
        if (checkbox.disabled) {
            checkbox.checked = false;
        }
    }
}

function openDelete(workflow, step) {
    const form = openDialog(deleteDialog, workflow.id, step.id);
    form.querySelector("#delete-workflow-step-message").textContent = "确定删除「" + step.name + "」吗？";
    deleteDialog.showModal();
}

if (createWorkflow) {
    createWorkflow.addEventListener("click", () => openWorkflow());
    bindDialog(workflowDialog, (data, id) => apiFetch(id ? "/api/workflows/" + id : "/api/workflows", {
        method: id ? "PATCH" : "POST",
        body: { name: data.get("name") },
    }), ({ workflow }, id) => {
        showToast(id ? "工作流名称已更新。" : "工作流已新建。");
        loadWorkflows(id ? page : 1, workflow.id);
    });

    stepDialog.querySelector("#workflow-step-primary").addEventListener("change", syncParticipantOptions);
    bindDialog(stepDialog, (data, workflowId, stepId) => {
        const path = stepId ? "/api/workflow-steps/" + stepId : "/api/workflows/" + workflowId + "/steps";
        return apiFetch(path, {
            method: stepId ? "PATCH" : "POST",
            body: {
                name: data.get("name"),
                sort: Number(data.get("sort")),
                duration_hours: Number(data.get("duration_hours")),
                needs_room: data.has("needs_room"),
                primary_skill_id: Number(data.get("primary_skill_id")),
                participant_skill_ids: data.getAll("participant_skill_ids").map(Number),
            },
        });
    }, (_, id) => {
        showToast("环节已保存。");
        loadWorkflow(Number(id));
    });

    bindDialog(deleteDialog, (_, workflowId, stepId) => apiFetch("/api/workflow-steps/" + stepId, {
        method: "DELETE",
    }), (_, id) => {
        showToast("环节已删除。");
        loadWorkflow(Number(id));
    });
}

previous.addEventListener("click", () => loadWorkflows(page - 1, null));
next.addEventListener("click", () => loadWorkflows(page + 1, null));

export function showWorkflowDirectory() {
    loadWorkflows();
}
