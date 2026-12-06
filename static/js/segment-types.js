import { apiFetch, showToast } from "./api.js";

const subjectTable = document.querySelector("#subject-list");
const segmentTypeTable = document.querySelector("#segment-type-list");
const subjectFilter = document.querySelector("#segment-type-filter");
const subjectDialog = document.querySelector("#subject-dialog");
const segmentTypeDialog = document.querySelector("#segment-type-dialog");
const createSegmentType = document.querySelector("#create-segment-type");
let subjectOptionsRequest;

async function catalogOptions(path, key) {
    const entries = [];
    let page = 1;
    let hasMore;
    do {
        const result = await apiFetch("/api/" + path + "?page=" + page);
        entries.push(...result[key]);
        hasMore = result.has_more;
        page += 1;
    } while (hasMore);
    return entries;
}

function fillOptions(select, items, placeholder, selected) {
    select.replaceChildren(
        new Option(placeholder, ""),
        ...items.map((item) => new Option(item.name, item.id)),
    );
    select.value = String(selected ?? "");
    if (select.selectedIndex < 0) {
        select.value = "";
    }
}

async function refreshSubjectOptions() {
    const request = catalogOptions("subjects", "subjects");
    subjectOptionsRequest = request;
    try {
        const subjects = await request;
        if (request === subjectOptionsRequest) {
            fillOptions(subjectFilter, subjects, "全部学科", subjectFilter.value);
        }
    } catch (error) {
        if (request === subjectOptionsRequest) {
            showToast(error.message);
        }
    }
}

function listLoader(table, key, readPage, renderRow, emptyMessage) {
    const section = table.closest("section");
    const status = section.querySelector('[role="status"]');
    const pagination = section.querySelector(".directory-pagination");
    const summary = pagination.querySelector("[data-page-summary]");
    const previous = pagination.querySelector("[data-prev]");
    const next = pagination.querySelector("[data-next]");
    let page = 1;
    let latest;

    async function load(requestedPage = 1) {
        const request = Symbol();
        latest = request;
        status.textContent = "正在加载…";
        status.hidden = false;
        table.hidden = true;
        pagination.hidden = true;
        try {
            const result = await readPage(requestedPage);
            if (request !== latest) {
                return;
            }
            page = result.page;
            const rows = result[key];
            const body = table.tBodies[0];
            body.replaceChildren();
            rows.forEach((record) => renderRow(body.insertRow(), record));
            table.hidden = rows.length === 0;
            status.hidden = rows.length > 0;
            status.textContent = emptyMessage;
            summary.textContent = "第 " + page + " 页";
            previous.disabled = page <= 1;
            next.disabled = !result.has_more;
            pagination.hidden = page <= 1 && !result.has_more;
        } catch (error) {
            if (request !== latest) {
                return;
            }
            const retry = document.createElement("button");
            retry.type = "button";
            retry.className = "text-button";
            retry.textContent = "重试";
            retry.addEventListener("click", () => load(requestedPage));
            status.textContent = error.message + " ";
            status.append(retry);
        }
    }

    previous.addEventListener("click", () => load(page - 1));
    next.addEventListener("click", () => load(page + 1));
    return load;
}

const loadSubjects = listLoader(
    subjectTable,
    "subjects",
    (page) => apiFetch("/api/subjects?page=" + page),
    (row, subject) => {
        row.insertCell().textContent = subject.name;
        row.insertCell().textContent = subject.sort;
    },
    "暂时没有学科。",
);

const loadSegmentTypes = listLoader(
    segmentTypeTable,
    "segment_types",
    (page) => {
        const query = new URLSearchParams({page});
        if (subjectFilter.value) {
            query.set("subject_id", subjectFilter.value);
        }
        return apiFetch("/api/segment-types?" + query);
    },
    (row, type) => {
        for (const value of [type.name, type.subject_name, type.workflow_name, type.sort]) {
            row.insertCell().textContent = value;
        }
        if (segmentTypeDialog) {
            const action = row.insertCell();
            const edit = document.createElement("button");
            edit.type = "button";
            edit.className = "text-button";
            edit.textContent = "编辑";
            edit.setAttribute("aria-label", "编辑段类型 " + type.name);
            edit.addEventListener("click", () => showSegmentTypeDialog(type));
            action.append(edit);
        }
    },
    "暂时没有段类型。",
);

subjectFilter.addEventListener("change", () => loadSegmentTypes());

export function showSegmentTypes() {
    loadSubjects();
    loadSegmentTypes();
    refreshSubjectOptions();
}

function dialogForm(dialog) {
    const form = dialog.querySelector("form");
    form.reset();
    form.querySelector(".form-error").hidden = true;
    return form;
}

function bindForm(dialog, submit, afterSave) {
    const form = dialog.querySelector("form");
    const errorMessage = form.querySelector(".form-error");
    const save = form.querySelector('button[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (save.disabled) {
            event.preventDefault();
        }
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (save.disabled) {
            return;
        }
        save.disabled = true;
        cancel.disabled = true;
        errorMessage.hidden = true;
        try {
            await submit(new FormData(form), form.dataset.id);
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
            return;
        } finally {
            save.disabled = false;
            cancel.disabled = false;
        }
        dialog.close();
        afterSave(form.dataset.id);
    });
}

function showSegmentTypeDialog(type, subjects = [], workflows = []) {
    const form = dialogForm(segmentTypeDialog);
    form.dataset.id = type?.id ?? "";
    form.querySelector("h2").textContent = type ? "编辑段类型" : "新增段类型";
    form.elements.name.value = type?.name ?? "";
    form.elements.sort.value = type?.sort ?? 0;
    const subjectSelect = form.elements.subject_id;
    const workflowSelect = form.elements.workflow_id;
    subjectSelect.disabled = Boolean(type);
    workflowSelect.disabled = Boolean(type);
    if (type) {
        subjectSelect.replaceChildren(new Option(type.subject_name, type.subject_id));
        workflowSelect.replaceChildren(new Option(type.workflow_name, type.workflow_id));
    } else {
        fillOptions(subjectSelect, subjects, "选择学科", subjectFilter.value);
        fillOptions(workflowSelect, workflows, "选择工作流");
    }
    segmentTypeDialog.showModal();
}

if (subjectDialog) {
    document.querySelector("#create-subject").addEventListener("click", () => {
        dialogForm(subjectDialog);
        subjectDialog.showModal();
    });
    bindForm(subjectDialog, (data) => apiFetch("/api/subjects", {
        method: "POST",
        body: {name: data.get("name"), sort: Number(data.get("sort"))},
    }), () => {
        showToast("学科已新增。");
        loadSubjects();
        refreshSubjectOptions();
    });

    createSegmentType.addEventListener("click", async () => {
        createSegmentType.disabled = true;
        try {
            const [subjects, workflows] = await Promise.all([
                catalogOptions("subjects", "subjects"),
                catalogOptions("workflows", "workflows"),
            ]);
            if (!subjects.length || !workflows.length) {
                showToast("请先创建学科和工作流。");
                return;
            }
            if (!createSegmentType.closest("[hidden]")) {
                showSegmentTypeDialog(null, subjects, workflows);
            }
        } catch (error) {
            showToast(error.message);
        } finally {
            createSegmentType.disabled = false;
        }
    });
    bindForm(segmentTypeDialog, (data, id) => {
        const body = {name: data.get("name"), sort: Number(data.get("sort"))};
        if (id) {
            return apiFetch("/api/segment-types/" + id, {method: "PATCH", body});
        }
        body.subject_id = Number(data.get("subject_id"));
        body.workflow_id = Number(data.get("workflow_id"));
        return apiFetch("/api/segment-types", {method: "POST", body});
    }, (id) => {
        showToast(id ? "段类型已更新。" : "段类型已新增。");
        loadSegmentTypes();
    });
}
