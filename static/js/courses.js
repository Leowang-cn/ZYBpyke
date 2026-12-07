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
const subjectTabs = document.querySelector("#course-subject-tabs");
const subjectPanel = document.querySelector("#course-subject-panel");
const courseSearch = document.querySelector("#course-search");
const clearCourseSearch = document.querySelector("#clear-course-search");
const filterStatus = document.querySelector("#course-filter-status");
const createCourse = document.querySelector("#create-course");
const batchCourse = document.querySelector("#batch-create-course");
const batchSegment = document.querySelector("#batch-create-segment");
const batchEditSegment = document.querySelector("#batch-edit-segment");
const selectCourseResults = document.querySelector("#select-course-results");
const segmentSelection = document.querySelector("#course-segment-selection");
const segmentSelectionStatus = document.querySelector("#course-segment-selection-status");
const clearSegmentSelection = document.querySelector("#clear-course-segment-selection");
const courseDialog = document.querySelector("#course-dialog");
const segmentDialog = document.querySelector("#segment-dialog");
const batchEditSegmentDialog = document.querySelector("#batch-edit-segment-dialog");
const deleteDialog = document.querySelector("#course-delete-dialog");

let currentCourse;
let subjects = [];
let activeSubjectId;
let courseQuery = "";
let selectionRequest;
let subjectsRequest;
let detailRequest;
const selectedCourses = new Set();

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
    const params = courseSearchParams();
    params.set("page", page);
    const { courses, has_more } = await apiFetch("/api/courses?" + params);
    return { items: courses, has_more };
}, (row, course) => {
    if (batchSegment) {
        const cell = row.insertCell();
        cell.className = "course-selection-cell";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = course.id;
        checkbox.checked = selectedCourses.has(course.id);
        checkbox.setAttribute("aria-label", "选择课程 " + course.title);
        checkbox.addEventListener("change", () => {
            selectionRequest = undefined;
            if (checkbox.checked) {
                selectedCourses.add(course.id);
            } else {
                selectedCourses.delete(course.id);
            }
            updateSegmentSelection();
        });
        cell.append(checkbox);
    }
    const link = document.createElement("a");
    link.href = "#/courses/" + course.id;
    link.textContent = course.title;
    row.insertCell().append(link);
    appendCells(row, [course.launch_date || "—"]);
}, "没有符合条件的课程。");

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

function courseSearchParams() {
    return new URLSearchParams({ subject_id: activeSubjectId, q: courseQuery });
}

function updateSegmentSelection() {
    if (!batchSegment) {
        return;
    }
    const count = selectedCourses.size;
    const selecting = Boolean(selectionRequest);
    selectCourseResults.disabled = selecting;
    batchSegment.disabled = selecting || count < 2;
    batchEditSegment.disabled = selecting || count < 2;
    clearSegmentSelection.hidden = count === 0 && !selecting;
    segmentSelectionStatus.textContent = count ? "已选 " + count + " 门课程" : "勾选至少两门课程后可批量操作。";
    if (selecting) {
        segmentSelectionStatus.textContent = "正在选择所有结果…";
    }
}

function syncCourseCheckboxes() {
    for (const checkbox of subjectPanel.querySelectorAll('#course-list-table input[type="checkbox"]')) {
        checkbox.checked = selectedCourses.has(Number(checkbox.value));
    }
    updateSegmentSelection();
}

function resetSegmentSelection() {
    selectionRequest = undefined;
    selectedCourses.clear();
    syncCourseCheckboxes();
}

async function selectAllCourseResults() {
    const request = Symbol();
    selectionRequest = request;
    updateSegmentSelection();
    try {
        const { course_ids: ids } = await apiFetch("/api/courses/selection?" + courseSearchParams());
        if (selectionRequest !== request) {
            return;
        }
        selectedCourses.clear();
        for (const id of ids) {
            selectedCourses.add(id);
        }
        if (!ids.length) {
            showToast("没有可选择的课程。");
        }
    } catch (error) {
        if (selectionRequest === request) {
            showToast(error.message);
        }
    } finally {
        if (selectionRequest === request) {
            selectionRequest = undefined;
            syncCourseCheckboxes();
        }
    }
}

function applyCourseSearch(query) {
    if (courseQuery !== query) {
        courseQuery = query;
        resetSegmentSelection();
    }
    courseSearch.elements.q.value = query;
    clearCourseSearch.hidden = !query;
    loadCourses(1);
}

courseSearch.addEventListener("submit", (event) => {
    event.preventDefault();
    applyCourseSearch(courseSearch.elements.q.value.trim());
});
clearCourseSearch.addEventListener("click", () => applyCourseSearch(""));

function activateSubject(subjectId) {
    if (subjectId !== activeSubjectId) {
        resetSegmentSelection();
        courseQuery = "";
        courseSearch.reset();
        clearCourseSearch.hidden = true;
    }
    activeSubjectId = subjectId;
    for (const tab of subjectTabs.children) {
        const active = Number(tab.dataset.subjectId) === subjectId;
        tab.setAttribute("aria-selected", String(active));
        tab.tabIndex = active ? 0 : -1;
        if (active) {
            subjectPanel.setAttribute("aria-labelledby", tab.id);
        }
    }
    subjectPanel.hidden = subjectId === undefined;
    if (subjectId !== undefined) {
        loadCourses(1);
    }
}

function renderSubjectTabs() {
    subjectTabs.replaceChildren(...subjects.map(({ id, name }) => {
        const tab = actionButton(name, () => {
            if (activeSubjectId !== id) {
                activateSubject(id);
            }
        });
        tab.id = "course-subject-" + id;
        tab.dataset.subjectId = id;
        tab.classList.add("course-subject-tab");
        tab.setAttribute("role", "tab");
        tab.setAttribute("aria-controls", subjectPanel.id);
        return tab;
    }));
}

subjectTabs.addEventListener("keydown", (event) => {
    const tabs = Array.from(subjectTabs.children);
    const index = tabs.indexOf(event.target);
    const nextIndex = {
        ArrowLeft: (index - 1 + tabs.length) % tabs.length,
        ArrowRight: (index + 1) % tabs.length,
        Home: 0,
        End: tabs.length - 1,
    }[event.key];
    if (index < 0 || nextIndex === undefined) {
        return;
    }
    event.preventDefault();
    tabs[nextIndex].click();
    tabs[nextIndex].focus();
});

async function refreshSubjects() {
    const request = Symbol();
    subjectsRequest = request;
    subjectTabs.replaceChildren();
    subjectPanel.hidden = true;
    showStatus(filterStatus, "正在加载学科…");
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
        renderSubjectTabs();
        const selected = choices.find(({ id }) => id === activeSubjectId) ?? choices[0];
        activateSubject(selected?.id);
        filterStatus.hidden = Boolean(selected);
        if (!selected) {
            showStatus(filterStatus, createCourse ? "请先在「学科与段类型」中新增学科。" : "暂无学科。");
        }
        if (createCourse) {
            createCourse.disabled = !selected;
            batchCourse.disabled = !selected;
            segmentSelection.hidden = !selected;
            updateSegmentSelection();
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
        setChoices(form.elements.subject_id, subjects, "选择学科", activeSubjectId);
    }
    courseDialog.showModal();
}

let segmentChoicesRequest;
let commonSegmentRequest;
let commonSegments = [];

async function openSegmentDialog(mode, segment) {
    const edit = mode === "edit";
    const batch = mode === "batch";
    const courseIds = batch ? Array.from(selectedCourses) : [currentCourse.id];
    const subjectId = batch ? activeSubjectId : currentCourse.subject_id;
    const heading = { edit: "编辑段", batch: "批量建段", create: "新增段" }[mode];
    const form = prepareDialog(segmentDialog, heading, mode);
    form.dataset.courseIds = courseIds.join(",");
    form.dataset.segmentId = segment?.id ?? "";
    form.elements.title.value = segment?.title ?? "";
    form.elements.sort.value = segment?.sort ?? "";
    form.elements.notes.value = segment?.notes ?? "";
    toggleField(form, "[data-segment-type]", !edit);
    toggleField(form, "[data-segment-sort]", edit);
    prepareBatchFields(form, batch, "#segment-title-label", "段名称");
    const target = form.querySelector("#segment-batch-target");
    target.hidden = !batch;
    if (batch) {
        target.textContent = "为已选的 " + courseIds.length + " 门课程创建相同的段。";
    }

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
            subject_id: subjectId,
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

function updateBatchEditFields(form) {
    const choice = form.elements.segment.value;
    const hasSegment = choice !== "";
    form.querySelector("#batch-edit-segment-fields").hidden = !hasSegment;
    let hasChanges = false;
    for (const checkbox of form.querySelectorAll("[data-segment-change]")) {
        const enabled = hasSegment && checkbox.checked;
        form.elements[checkbox.dataset.segmentChange].disabled = !enabled;
        hasChanges ||= enabled;
    }
    form.querySelector('[type="submit"]').disabled = !hasChanges || form.querySelector("[data-cancel]").disabled;
}

function chooseCommonSegment(form) {
    const segment = commonSegments[form.elements.segment.value];
    for (const checkbox of form.querySelectorAll("[data-segment-change]")) {
        checkbox.checked = false;
        const field = checkbox.dataset.segmentChange;
        const value = segment?.[field];
        form.elements[field].value = field === "sort" && !Number.isSafeInteger(value) ? "" : value ?? "";
    }
    updateBatchEditFields(form);
}

async function openBatchEditSegments() {
    const courseIds = Array.from(selectedCourses);
    const form = prepareDialog(batchEditSegmentDialog, "批量编辑段", "batch-edit");
    form.dataset.courseIds = courseIds.join(",");
    form.querySelector("#batch-edit-segment-target").textContent = "将同时更新 " + courseIds.length + " 门课程中的所选段。";
    const select = form.elements.segment;
    commonSegments = [];
    select.replaceChildren(new Option("正在查找共同段…", ""));
    select.disabled = true;
    chooseCommonSegment(form);
    const request = Symbol();
    commonSegmentRequest = request;
    batchEditSegmentDialog.showModal();

    try {
        const { segments } = await apiFetch("/api/segments/batch/common", {
            method: "POST", body: { course_ids: courseIds },
        });
        if (commonSegmentRequest !== request || !batchEditSegmentDialog.open) {
            return;
        }
        commonSegments = segments;
        select.replaceChildren(new Option(segments.length ? "选择共同段" : "所选课程没有共同段", ""));
        for (const [index, segment] of segments.entries()) {
            select.add(new Option(segment.title + " · " + segment.segment_type_name, index));
        }
        select.disabled = !segments.length;
    } catch (error) {
        if (commonSegmentRequest === request && batchEditSegmentDialog.open) {
            select.replaceChildren(new Option("共同段加载失败", ""));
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
    batchSegment.addEventListener("click", () => openSegmentDialog("batch"));
    batchEditSegment.addEventListener("click", openBatchEditSegments);
    selectCourseResults.addEventListener("click", selectAllCourseResults);
    clearSegmentSelection.addEventListener("click", resetSegmentSelection);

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
            activateSubject(result.courses[0].subject_id);
            showToast("已新建 " + result.courses.length + " 门课程。");
        } else {
            activateSubject(result.course.subject_id);
            showToast("课程已新建。");
            window.location.hash = "#/courses/" + result.course.id;
        }
    });

    bindDialog(segmentDialog, (fields, { mode, courseIds, segmentId }) => {
        const body = { title: fields.get("title"), notes: fields.get("notes") };
        if (mode === "edit") {
            body.sort = Number(fields.get("sort"));
            return apiFetch("/api/segments/" + segmentId, { method: "PATCH", body });
        }
        const ids = courseIds.split(",").map(Number);
        body.segment_type_id = Number(fields.get("segment_type_id"));
        if (mode === "batch") {
            body.course_ids = ids;
            body.count = Number(fields.get("count"));
            return apiFetch("/api/segments/batch", { method: "POST", body });
        }
        body.course_id = ids[0];
        return apiFetch("/api/segments", { method: "POST", body });
    }, (result, { mode, courseIds }) => {
        if (mode === "batch") {
            showToast("已为 " + courseIds.split(",").length + " 门课程新建 " + result.segments.length + " 个段。");
            return;
        }
        showToast(mode === "edit" ? "段已更新。" : "段已新增。");
        if (routeShowsCourse(courseIds)) {
            loadSegments();
            loadTasks();
        }
    });

    const batchEditForm = batchEditSegmentDialog.querySelector("form");
    batchEditForm.elements.segment.addEventListener("change", () => chooseCommonSegment(batchEditForm));
    for (const checkbox of batchEditForm.querySelectorAll("[data-segment-change]")) {
        checkbox.addEventListener("change", () => updateBatchEditFields(batchEditForm));
    }
    bindDialog(batchEditSegmentDialog, (fields, { courseIds }) => {
        const segment = commonSegments[fields.get("segment")];
        const body = {
            course_ids: courseIds.split(",").map(Number),
            segment_ids: segment.segment_ids,
            match: { title: segment.title, segment_type_id: segment.segment_type_id },
        };
        for (const field of ["title", "sort", "notes"]) {
            if (fields.has(field)) {
                body[field] = field === "sort" ? Number(fields.get(field)) : fields.get(field);
            }
        }
        return apiFetch("/api/segments/batch", { method: "PATCH", body });
    }, ({ updated_count: count }) => showToast("已更新 " + count + " 个段。"));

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
