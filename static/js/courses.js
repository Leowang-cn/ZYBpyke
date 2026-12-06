import { apiFetch, listChoices, showToast } from "./api.js";
import { bindBatchAssignment } from "./batch-assignment.js";
import { openBatchDeliverableEditor } from "./deliverables.js";
import { attachmentPanel } from "./attachments.js";

import { openTaskDetail, taskStatusLabels, taskWarnings } from "./task-detail.js";

const courseAttachments = attachmentPanel("course");
const listPanel = document.querySelector("#course-list-panel");
const detailPanel = document.querySelector("#course-detail-panel");
const detailName = document.querySelector("#course-detail-name");
const detailStatus = document.querySelector("#course-detail-status");
const detailMeta = document.querySelector("#course-detail-meta");
const detailActions = document.querySelector("#course-detail-actions");
const segmentsPanel = document.querySelector("#course-segments-panel");
const tasksPanel = document.querySelector("#course-tasks-panel");
const taskScheduleFilter = document.querySelector("#course-task-schedule-filter");
const subjectFilter = document.querySelector("#course-subject-filter");
const filterStatus = document.querySelector("#course-filter-status");
const createCourse = document.querySelector("#create-course");
const batchCourse = document.querySelector("#batch-create-course");
const courseDialog = document.querySelector("#course-dialog");
const segmentDialog = document.querySelector("#segment-dialog");
const deleteDialog = document.querySelector("#course-delete-dialog");

let currentCourse;
let subjects = [];
let subjectsRequest;
let detailRequest;

function actionButton(label, onClick, accessibleLabel = label) {
    const button = document.createElement("button");
    button.className = "text-button";
    button.type = "button";
    button.textContent = label;
    button.setAttribute("aria-label", accessibleLabel);
    button.addEventListener("click", onClick);
    return button;
}

function showRetry(status, error, retry) {
    status.hidden = false;
    status.replaceChildren(error.message + " ", actionButton("重试", retry));
}

function showStatus(status, message) {
    status.textContent = message;
    status.hidden = false;
}

function tablePager(prefix, fetchPage, renderRow, emptyMessage) {
    const table = document.querySelector("#" + prefix + "-table");
    const status = document.querySelector("#" + prefix + "-status");
    const pagination = document.querySelector("#" + prefix + "-pagination");
    const previous = pagination.querySelector("[data-prev]");
    const next = pagination.querySelector("[data-next]");
    let page = 1;
    let currentRequest;

    async function load(number = page) {
        const request = Symbol();
        currentRequest = request;
        table.hidden = true;
        pagination.hidden = true;
        showStatus(status, "正在加载…");

        try {
            const { items, has_more: hasMore } = await fetchPage(number);
            if (currentRequest !== request) {
                return;
            }
            if (items.length === 0 && number > 1) {
                await load(number - 1);
                return;
            }
            page = number;
            const rows = table.tBodies[0];
            rows.replaceChildren();
            for (const item of items) {
                renderRow(rows.insertRow(), item);
            }
            table.hidden = items.length === 0;
            status.textContent = emptyMessage;
            status.hidden = items.length > 0;
            pagination.hidden = page === 1 && !hasMore;
            pagination.querySelector("[data-page-summary]").textContent = "第 " + page + " 页";
            previous.disabled = page === 1;
            next.disabled = !hasMore;
        } catch (error) {
            if (currentRequest === request) {
                showRetry(status, error, () => load(number));
            }
        }
    }

    previous.addEventListener("click", () => load(page - 1));
    next.addEventListener("click", () => load(page + 1));
    return load;
}

function routeShowsCourse(id) {
    return window.location.hash === "#/courses/" + id;
}

function appendCells(row, values) {
    for (const value of values) {
        row.insertCell().textContent = value;
    }
}

const batchAssignment = bindBatchAssignment((courseId) => {
    if (routeShowsCourse(courseId)) {
        loadTasks();
    }
});

const loadCourses = tablePager("course-list", async (page) => {
    const params = new URLSearchParams({ page });
    if (subjectFilter.value) {
        params.set("subject_id", subjectFilter.value);
    }
    const { courses, has_more } = await apiFetch("/api/courses?" + params);
    return { items: courses, has_more };
}, (row, course) => {
    const link = document.createElement("a");
    link.href = "#/courses/" + course.id;
    link.textContent = course.title;
    row.insertCell().append(link);
    appendCells(row, [course.subject_name, course.launch_date || "—"]);
}, "当前学科暂无课程。");

const loadSegments = tablePager("course-segments", async (page) => {
    const params = new URLSearchParams({ course_id: currentCourse.id, page });
    const { segments, has_more } = await apiFetch("/api/segments?" + params);
    return { items: segments, has_more };
}, (row, segment) => {
    appendCells(row, [segment.sort, segment.title, segment.segment_type_name]);
    const notes = row.insertCell();
    notes.className = "course-note-cell";
    notes.textContent = segment.notes || "—";
    if (segmentDialog) {
        const actions = row.insertCell();
        actions.className = "directory-actions";
        const edit = actionButton("编辑", () => openSegmentDialog("edit", segment), "编辑段 " + segment.title);
        const remove = actionButton("删除", () => openDeleteDialog(currentCourse, segment), "删除段 " + segment.title);
        remove.classList.add("danger-text");
        actions.append(edit, remove);
    }
}, "此课程暂无段。");

const loadTasks = tablePager("course-tasks", async (page) => {
    const params = new URLSearchParams({ course_id: currentCourse.id, page });
    if (taskScheduleFilter.value) {
        params.set("unscheduled", taskScheduleFilter.value);
    }
    const { tasks, has_more } = await apiFetch("/api/tasks?" + params);
    return { items: tasks, has_more };
}, (row, task) => {
    batchAssignment?.addTaskCell(row, task);
    row.insertCell().textContent = task.segment_title;
    const label = "查看 " + task.segment_title + " · " + task.name + " 详情";
    const detail = actionButton(task.name, () => {
        openTaskDetail(task.id, () => {
            if (routeShowsCourse(task.course_id)) {
                loadTasks();
            }
        });
    }, label);
    detail.classList.add("task-name-button");
    row.insertCell().append(detail);
    appendCells(row, [
        task.primary_assignee_name || "未指派",
        task.duration_hours + " 小时",
        task.needs_room ? "是" : "否",
        task.plan_start_at && task.plan_end_at
            ? task.plan_start_at + " 至 " + task.plan_end_at
            : "未排期",
    ]);
    const state = row.insertCell();
    state.textContent = taskStatusLabels[task.status] ?? task.status;
    const warnings = taskWarnings(task);
    if (warnings.length) {
        const alert = document.createElement("div");
        alert.className = "task-detail-warning";
        alert.textContent = warnings.join(" · ");
        state.append(alert);
    }
}, "当前筛选下暂无任务。");

function setChoices(select, choices, placeholderText, selectedId = "") {
    select.replaceChildren(new Option(placeholderText, ""));
    for (const { name, id } of choices) {
        select.add(new Option(name, id));
    }
    select.value = String(selectedId);
    if (select.selectedIndex === -1) {
        select.value = "";
    }
}

async function refreshSubjects() {
    const request = Symbol();
    subjectsRequest = request;
    const selectedId = subjectFilter.value;
    filterStatus.hidden = true;
    subjectFilter.disabled = true;
    if (createCourse) {
        createCourse.disabled = true;
        batchCourse.disabled = true;
    }

    try {
        const choices = await listChoices("/api/subjects", "subjects");
        if (subjectsRequest !== request) {
            return;
        }
        subjects = choices;
        setChoices(subjectFilter, choices, "全部学科", selectedId);
        subjectFilter.disabled = false;
        if (subjectFilter.value !== selectedId) {
            loadCourses(1);
        }
        if (createCourse) {
            createCourse.disabled = !choices.length;
            batchCourse.disabled = !choices.length;
            if (!choices.length) {
                showStatus(filterStatus, "请先在「学科与段类型」中新增学科。");
            }
        }
    } catch (error) {
        if (subjectsRequest === request) {
            showRetry(filterStatus, error, refreshSubjects);
        }
    }
}

function renderCourse(course) {
    currentCourse = course;
    courseAttachments.show(course.id, Boolean(detailActions), Boolean(detailActions), course.title);
    detailName.textContent = course.title;
    document.querySelector("#course-detail-subject").textContent = course.subject_name;
    document.querySelector("#course-detail-launch").textContent = course.launch_date || "—";
    document.querySelector("#course-detail-notes").textContent = course.notes;
    document.querySelector("#course-detail-notes-field").hidden = !course.notes;
    detailStatus.hidden = true;
    detailMeta.hidden = false;
    if (detailActions) {
        detailActions.hidden = false;
    }
}

async function loadCourse(id) {
    const request = Symbol();
    detailRequest = request;
    currentCourse = undefined;
    courseAttachments.hide();
    detailName.textContent = "课程资料";
    detailMeta.hidden = true;
    segmentsPanel.hidden = true;
    tasksPanel.hidden = true;
    if (detailActions) {
        detailActions.hidden = true;
    }
    showStatus(detailStatus, "正在加载…");

    try {
        const { course } = await apiFetch("/api/courses/" + id);
        if (detailRequest !== request || !routeShowsCourse(id)) {
            return;
        }
        renderCourse(course);
        segmentsPanel.hidden = false;
        tasksPanel.hidden = false;
        loadSegments(1);
        loadTasks(1);
    } catch (error) {
        if (detailRequest === request && routeShowsCourse(id)) {
            showRetry(detailStatus, error, () => loadCourse(id));
        }
    }
}

subjectFilter.addEventListener("change", () => loadCourses(1));
document.querySelector("#open-batch-deliverable").addEventListener("click", () => {
    const courseId = currentCourse?.id;
    if (courseId) {
        openBatchDeliverableEditor(courseId, () => {
            if (routeShowsCourse(courseId)) {
                loadTasks();
            }
        });
    }
});
taskScheduleFilter.addEventListener("change", () => {
    batchAssignment?.reset();
    loadTasks(1);
});

window.addEventListener("hashchange", () => {
    if (!routeShowsCourse(currentCourse?.id)) {
        batchAssignment?.reset();
    }
});

export function showCourses(courseId = null) {
    batchAssignment?.reset();
    const showDetail = courseId !== null;
    listPanel.hidden = showDetail;
    detailPanel.hidden = !showDetail;
    if (showDetail) {
        loadCourse(courseId);
    } else {
        courseAttachments.hide();
        loadCourses(1);
        refreshSubjects();
    }
}

function toggleField(form, selector, visible) {
    const container = form.querySelector(selector);
    container.hidden = !visible;
    container.querySelector("input, select").disabled = !visible;
}

function showFormError(form, message) {
    const error = form.querySelector(".form-error");
    error.hidden = false;
    error.textContent = message;
}

function prepareDialog(dialog, heading, mode) {
    const form = dialog.querySelector("form");
    form.reset();
    form.dataset.mode = mode;
    form.querySelector("h2").textContent = heading;
    form.querySelector(".form-error").hidden = true;
    form.querySelector('[type="submit"]').disabled = false;
    return form;
}

function prepareBatchFields(form, batch, labelSelector, simpleLabel) {
    toggleField(form, "[data-batch-count]", batch);
    form.querySelector("[data-batch-hint]").hidden = !batch;
    form.querySelector(labelSelector).textContent = batch ? simpleLabel + "前缀" : simpleLabel;
}

function bindDialog(dialog, onSubmit, onSuccess) {
    const form = dialog.querySelector("form");
    const submit = form.querySelector('[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (cancel.disabled) {
            event.preventDefault();
        }
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submit.disabled) {
            return;
        }
        submit.disabled = true;
        cancel.disabled = true;
        form.querySelector(".form-error").hidden = true;
        const context = { ...form.dataset };
        let result;
        try {
            result = await onSubmit(new FormData(form), context);
        } catch (error) {
            showFormError(form, error.message);
            return;
        } finally {
            submit.disabled = false;
            cancel.disabled = false;
        }
        dialog.close();
        onSuccess(result, context);
    });
}

function openCourseDialog(mode, course) {
    const edit = mode === "edit";
    const batch = mode === "batch";
    const heading = { edit: "编辑课程", batch: "批量建课", create: "新建课程" }[mode];
    const form = prepareDialog(courseDialog, heading, mode);
    form.dataset.courseId = course?.id ?? "";
    form.elements.title.value = course?.title ?? "";
    form.elements.launch_date.value = course?.launch_date ?? "";
    form.elements.launch_date.required = !edit || Boolean(course.launch_date);
    form.elements.notes.value = course?.notes ?? "";
    toggleField(form, "[data-course-subject]", !edit);
    prepareBatchFields(form, batch, "#course-title-label", "课程名称");
    if (!edit) {
        setChoices(form.elements.subject_id, subjects, "选择学科", subjectFilter.value);
    }
    courseDialog.showModal();
}

let segmentChoicesRequest;

async function openSegmentDialog(mode, segment) {
    const course = currentCourse;
    const edit = mode === "edit";
    const batch = mode === "batch";
    const heading = { edit: "编辑段", batch: "批量建段", create: "新增段" }[mode];
    const form = prepareDialog(segmentDialog, heading, mode);
    form.dataset.courseId = course.id;
    form.dataset.segmentId = segment?.id ?? "";
    form.elements.title.value = segment?.title ?? "";
    form.elements.sort.value = segment?.sort ?? "";
    form.elements.notes.value = segment?.notes ?? "";
    toggleField(form, "[data-segment-type]", !edit);
    toggleField(form, "[data-segment-sort]", edit);
    prepareBatchFields(form, batch, "#segment-title-label", "段名称");

    const request = Symbol();
    segmentChoicesRequest = request;
    const submit = form.querySelector('[type="submit"]');
    const type = form.elements.segment_type_id;
    if (!edit) {
        submit.disabled = true;
        setChoices(type, [], "正在加载…");
    }
    segmentDialog.showModal();
    if (edit) {
        return;
    }

    try {
        const choices = await listChoices("/api/segment-types", "segment_types", {
            subject_id: course.subject_id,
        });
        if (segmentChoicesRequest !== request || !segmentDialog.open) {
            return;
        }
        setChoices(type, choices, "选择段类型");
        submit.disabled = !choices.length;
        if (!choices.length) {
            showFormError(form, "请先在「学科与段类型」中为本学科新增段类型。");
        }
    } catch (error) {
        if (segmentChoicesRequest === request && segmentDialog.open) {
            setChoices(type, [], "段类型加载失败");
            showFormError(form, error.message);
        }
    }
}

function openDeleteDialog(course, segment) {
    const entity = segment ? "段" : "课程";
    const title = segment?.title ?? course.title;
    const affected = segment ? "此段及下属任务" : "此课程及下属的段和任务";
    const form = prepareDialog(deleteDialog, "删除" + entity, segment ? "segment" : "course");
    form.dataset.courseId = course.id;
    form.dataset.segmentId = segment?.id ?? "";
    document.querySelector("#course-delete-message").textContent =
        "确定删除「" + title + "」？" + affected + "将一并删除。";
    deleteDialog.showModal();
}

if (createCourse) {
    createCourse.addEventListener("click", () => openCourseDialog("create"));
    batchCourse.addEventListener("click", () => openCourseDialog("batch"));
    document.querySelector("#edit-course").addEventListener("click", () => openCourseDialog("edit", currentCourse));
    document.querySelector("#delete-course").addEventListener("click", () => openDeleteDialog(currentCourse));
    document.querySelector("#create-segment").addEventListener("click", () => openSegmentDialog("create"));
    document.querySelector("#batch-create-segment").addEventListener("click", () => openSegmentDialog("batch"));

    bindDialog(courseDialog, (fields, { mode, courseId }) => {
        const body = {
            title: fields.get("title"),
            notes: fields.get("notes"),
        };
        const launchDate = fields.get("launch_date");
        if (launchDate) {
            body.launch_date = launchDate;
        }
        if (mode === "edit") {
            return apiFetch("/api/courses/" + courseId, { method: "PATCH", body });
        }
        body.subject_id = Number(fields.get("subject_id"));
        if (mode === "batch") {
            body.count = Number(fields.get("count"));
        }
        const path = mode === "batch" ? "/api/courses/batch" : "/api/courses";
        return apiFetch(path, { method: "POST", body });
    }, (result, { mode, courseId }) => {
        if (mode === "edit") {
            if (routeShowsCourse(courseId)) {
                renderCourse(result.course);
            }
            showToast("课程已更新。");
        } else if (mode === "batch") {
            subjectFilter.value = String(result.courses[0].subject_id);
            loadCourses(1);
            showToast("已新建 " + result.courses.length + " 门课程。");
        } else {
            showToast("课程已新建。");
            window.location.hash = "#/courses/" + result.course.id;
        }
    });

    bindDialog(segmentDialog, (fields, { mode, courseId, segmentId }) => {
        const body = { title: fields.get("title"), notes: fields.get("notes") };
        if (mode === "edit") {
            body.sort = Number(fields.get("sort"));
            return apiFetch("/api/segments/" + segmentId, { method: "PATCH", body });
        }
        body.course_id = Number(courseId);
        body.segment_type_id = Number(fields.get("segment_type_id"));
        if (mode === "batch") {
            body.count = Number(fields.get("count"));
        }
        const path = mode === "batch" ? "/api/segments/batch" : "/api/segments";
        return apiFetch(path, { method: "POST", body });
    }, (result, { mode, courseId }) => {
        if (mode === "batch") {
            showToast("已新建 " + result.segments.length + " 个段。");
        } else {
            showToast(mode === "edit" ? "段已更新。" : "段已新增。");
        }
        if (routeShowsCourse(courseId)) {
            loadSegments();
            loadTasks();
        }
    });

    bindDialog(deleteDialog, (_, { mode, courseId, segmentId }) => {
        const path = mode === "segment" ? "/api/segments/" + segmentId : "/api/courses/" + courseId;
        return apiFetch(path, { method: "DELETE" });
    }, (_, { mode, courseId }) => {
        showToast(mode === "segment" ? "段已删除。" : "课程已删除。");
        if (!routeShowsCourse(courseId)) {
            return;
        }
        if (mode === "segment") {
            loadSegments();
            loadTasks();
        } else {
            window.location.hash = "#/courses";
        }
    });
}
