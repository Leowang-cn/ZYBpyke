import { apiFetch, showToast } from "./api.js";
import { openTaskDetail, taskWarnings } from "./task-detail.js";

const directory = document.querySelector("#gantt-directory");
const timeline = document.querySelector("#gantt-timeline");
const courseSelect = document.querySelector("#gantt-course");
const segmentSelect = document.querySelector("#gantt-segment");
const stepSelect = document.querySelector("#gantt-step");
const scaleSelect = document.querySelector("#gantt-scale");
const batchButton = document.querySelector("#gantt-batch");
const selectionStatus = document.querySelector("#gantt-selection-status");
const clearSelectionButton = document.querySelector("#gantt-clear-selection");
const status = document.querySelector("#gantt-status");
const dialog = document.querySelector("#gantt-schedule-dialog");
const canSchedule = directory.dataset.canSchedule === "true";
const gantt = window.dhtmlxgantt?.gantt;

let selectedCourse = "";
let selectedSegment = "";
let selectedStep = "";
let allData;
let activeRequest;
let initialized = false;
let launchMarkers = [];
const selectedTaskIds = new Set();

function escapeHtml(value) {
    const node = document.createElement("span");
    node.textContent = value;
    return node.innerHTML.replace(/"/g, "&quot;");
}

function parseWallTime(value) {
    const [year, month, day, hours, minutes] = value.split(/[- :]/).map(Number);
    const date = new Date(0);
    date.setFullYear(year, month - 1, day);
    date.setHours(hours, minutes, 0, 0);
    return date;
}

function datePart(date) {
    const year = String(date.getFullYear()).padStart(4, "0");
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return [year, month, day].join("-");
}

function timePart(date) {
    return [date.getHours(), date.getMinutes()].map((part) => String(part).padStart(2, "0")).join(":");
}

function defaultStart() {
    const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format();
    return today + " 09:00";
}

function showStatus(message, retry) {
    status.hidden = false;
    status.textContent = message;
    if (retry) {
        const button = document.createElement("button");
        button.className = "text-button";
        button.type = "button";
        button.textContent = "重试";
        button.addEventListener("click", retry);
        status.append(" ", button);
    }
}

async function getAll(path, key, filters = {}) {
    const result = [];
    let page = 1;
    let hasMore;
    do {
        const query = new URLSearchParams({ ...filters, page });
        const data = await apiFetch(path + "?" + query);
        result.push(...data[key]);
        hasMore = data.has_more;
        page += 1;
    } while (hasMore);
    return result;
}

function chartTaskId(task) {
    return "task-" + task.id;
}

function taskLabel(task) {
    return [
        task.plan_start_at.slice(11) + " 起",
        (task.duration_hours || 1) + " 小时",
        ...taskWarnings(task),
    ].join(" · ");
}

function renderGridActions(row) {
    const detailButton = row.task
        ? '<button type="button" class="gantt-grid-action" data-gantt-detail>详情</button>'
        : "";
    if (!canSchedule || !row.scheduleKind) {
        return detailButton;
    }

    const scheduleButton = '<button type="button" class="gantt-grid-action" data-gantt-schedule>' +
        '排期</button>';
    const durationButton = '<button type="button" class="gantt-grid-action" data-gantt-duration>' +
        '用时</button>';
    return detailButton + scheduleButton + (row.scheduleKind === "task" ? durationButton : "");
}

function renderSelection(row) {
    if (!canSchedule || !row.task || row.task.is_temp) {
        return "";
    }
    const checked = selectedTaskIds.has(row.task.id) ? " checked" : "";
    return '<input type="checkbox" data-gantt-select="' + row.task.id + '" aria-label="选择环节 ' +
        escapeHtml(row.task.course_title + " · " + row.task.segment_title + " · " + row.task.name) + '"' + checked + ">";
}

function selectedTasks() {
    if (!allData) {
        return [];
    }
    const selected = new Map(allData.tasks.map((task) => [task.id, task]));
    return Array.from(selectedTaskIds, (id) => selected.get(id))
        .filter((task) => task && !task.is_temp);
}

function updateBatchSelection() {
    if (!batchButton) {
        return;
    }
    const tasks = selectedTasks();
    clearSelectionButton.disabled = tasks.length === 0;
    const sameStep = tasks.length > 0 && tasks.every((task) => task.step_id === tasks[0].step_id);
    const differentSegments = new Set(tasks.map((task) => task.segment_id)).size === tasks.length;
    batchButton.disabled = tasks.length < 2 || !sameStep || !differentSegments;
    if (!tasks.length) {
        selectionStatus.textContent = "勾选至少两个同环节任务。";
    } else if (!sameStep) {
        selectionStatus.textContent = "已选 " + tasks.length + " 个环节，请选择相同工作流的环节。";
    } else if (!differentSegments) {
        selectionStatus.textContent = "已选环节中有同一段的重复环节，请调整选择。";
    } else {
        selectionStatus.textContent = "已选 " + tasks.length + " 个环节（跨筛选保留）。";
    }
}

function scheduleOptions(row) {
    if (row.scheduleKind === "task") {
        const task = row.task;
        return { task, title: task.segment_title + " · " + task.name, start: task.plan_start_at };
    }

    const segment = allData.segments.find((item) => item.id === row.recordId);
    const first = allData.tasks.find((item) => item.segment_id === segment.id && !item.is_temp);
    return { segment, title: segment.title + " · 段内顺延", start: first?.plan_start_at };
}

function applyScale(unit) {
    gantt.config.scales = unit === "hour"
        ? [{ unit: "day", step: 1, date: "%m-%d" }, { unit: "hour", step: 1, date: "%H:%i" }]
        : [{ unit: "day", step: 1, date: "%m-%d %D" }];
    gantt.config.min_column_width = unit === "hour" ? 42 : 96;
    gantt.config.scale_height = unit === "hour" ? 52 : 34;
}

function ensureTimeline() {
    if (initialized) {
        return;
    }
    if (!gantt) {
        throw new Error("甘特图组件加载失败。");
    }

    gantt.i18n.setLocale("cn");
    gantt.plugins({ marker: true, tooltip: true });
    Object.assign(gantt.config, {
        readonly: !canSchedule,
        autosize: "y",
        drag_progress: false,
        drag_resize: false,
        drag_links: false,
        show_progress: false,
        show_links: false,
        details_on_dblclick: false,
        select_task: false,
        scroll_on_click: false,
        round_dnd_dates: false,
        time_step: 60,
        duration_unit: "minute",
        row_height: 34,
        grid_width: canSchedule ? 360 : 280,
        columns: [
            ...(canSchedule ? [{ name: "selection", label: "", width: 38, align: "center", template: renderSelection }] : []),
            { name: "text", label: "课程 / 段 / 环节", tree: true, width: "*", template: (row) => escapeHtml(row.text) },
            { name: "actions", label: "操作", width: canSchedule ? 132 : 50, align: "center", template: renderGridActions },
        ],
    });
    gantt.templates.task_text = () => "";
    gantt.templates.rightside_text = (_start, _end, row) => escapeHtml(row.scheduleLabel || "");
    gantt.templates.tooltip_text = (_start, _end, row) => {
        const task = row.task;
        if (!task || !task.plan_start_at || !task.plan_end_at) {
            return escapeHtml(row.text);
        }
        return [
            escapeHtml(task.name),
            "开始 " + escapeHtml(task.plan_start_at),
            "结束 " + escapeHtml(task.plan_end_at),
            "理论用时 " + task.duration_hours + " 小时",
            ...taskWarnings(task),
        ].join("<br>");
    };
    gantt.templates.task_class = (_start, _end, row) => {
        if (row.task?.needs_reschedule || row.task?.overload || row.task?.overlap) {
            return "gantt-warning";
        }
        return row.task?.is_temp ? "gantt-temporary" : "";
    };

    if (canSchedule) {
        gantt.attachEvent("onBeforeTaskDrag", (id, mode) => {
            const row = gantt.getTask(id);
            return mode === "move" && row.scheduleKind === "task" && !dialog.open;
        });
        gantt.attachEvent("onBeforeTaskChanged", (id, mode, original) => {
            const row = gantt.getTask(id);
            if (mode === "move" && +row.start_date !== +original.start_date) {
                const start = datePart(row.start_date) + " " + timePart(row.start_date);
                queueMicrotask(() => openSchedule({ ...scheduleOptions(row), start }));
            }
            return false;
        });
    }
    gantt.attachEvent("onTaskClick", (id, event) => {
        const row = gantt.getTask(id);
        if (event.target.closest("[data-gantt-select]")) {
            return false;
        }
        if (event.target.closest("[data-gantt-detail]")) {
            openTaskDetail(row.task.id, () => {
                if (!directory.hidden) {
                    showGantt();
                }
            });
            return false;
        }
        if (!canSchedule) {
            return true;
        }

        if (event.target.closest("[data-gantt-duration]")) {
            openSchedule({ ...scheduleOptions(row), editDuration: true });
            return false;
        }
        if (event.target.closest("[data-gantt-schedule]") ||
            (row.scheduleKind === "task" && event.target.closest(".gantt_task_line"))) {
            openSchedule(scheduleOptions(row));
            return false;
        }
        return true;
    });

    applyScale(scaleSelect.value);
    gantt.init(timeline);
    initialized = true;
}

function timelineDates(data) {
    let earliest = Infinity;
    let latest = -Infinity;
    for (const task of data.tasks) {
        if (!task.plan_start_at || !task.plan_end_at) {
            continue;
        }
        earliest = Math.min(earliest, parseWallTime(task.plan_start_at).getTime());
        latest = Math.max(latest, parseWallTime(task.plan_end_at).getTime());
    }
    for (const course of data.courses) {
        if (!course.launch_date) {
            continue;
        }
        const launchDate = parseWallTime(course.launch_date + " 00:00").getTime();
        earliest = Math.min(earliest, launchDate);
        latest = Math.max(latest, launchDate);
    }
    if (!Number.isFinite(earliest)) {
        const start = parseWallTime(defaultStart()).getTime();
        earliest = start;
        latest = start;
    }
    const first = new Date(earliest);
    const last = new Date(latest);
    first.setHours(0, 0, 0, 0);
    last.setHours(0, 0, 0, 0);
    first.setDate(first.getDate() - 2);
    last.setDate(last.getDate() + 8);
    return { first, last };
}

function renderTimeline(data, focusStart) {
    timeline.hidden = false;
    ensureTimeline();
    const scroll = gantt.getScrollState();
    gantt.clearAll();
    const courseRows = data.courses.map((course) => ({
        id: "course-" + course.id,
        text: course.subject_name + " · " + course.title,
        type: gantt.config.types.project,
        open: true,
        readonly: true,
    }));
    const segmentRows = data.segments.map((segment) => ({
        id: "segment-" + segment.id,
        parent: "course-" + segment.course_id,
        text: segment.title,
        type: gantt.config.types.project,
        open: true,
        readonly: true,
        scheduleKind: "segment",
        recordId: segment.id,
    }));
    const taskRows = data.tasks.map((task) => {
        const isScheduled = Boolean(task.plan_start_at && task.plan_end_at);
        return {
            id: chartTaskId(task),
            parent: task.is_temp ? "task-" + task.parent_id : "segment-" + task.segment_id,
            text: task.name,
            open: true,
            readonly: task.is_temp,
            scheduleKind: task.is_temp ? undefined : "task",
            recordId: task.id,
            task,
            unscheduled: !isScheduled,
            start_date: isScheduled ? parseWallTime(task.plan_start_at) : undefined,
            end_date: isScheduled ? parseWallTime(task.plan_end_at) : undefined,
            scheduleLabel: isScheduled ? taskLabel(task) : "",
        };
    });
    const rows = [...courseRows, ...segmentRows, ...taskRows];

    const { first, last } = timelineDates(data);
    timeline.style.height = Math.max(420, rows.length * 34 + gantt.config.scale_height + 8) + "px";
    gantt.config.start_date = first;
    gantt.config.end_date = last;
    for (const marker of launchMarkers) {
        gantt.deleteMarker(marker);
    }
    launchMarkers = [];
    for (const course of data.courses.filter((item) => item.launch_date)) {
        launchMarkers.push(gantt.addMarker({
            start_date: parseWallTime(course.launch_date + " 00:00"),
            css: "gantt-launch",
            text: "上架日",
            title: course.subject_name + " · " + course.title + "，目标上架日 " + course.launch_date,
        }));
    }
    gantt.parse({ data: rows });
    gantt.setSizes();
    if (focusStart) {
        gantt.showDate(parseWallTime(focusStart));
    } else {
        gantt.scrollTo(scroll.x, scroll.y);
    }
}

function populateFilters() {
    const coursesById = new Map(allData.courses.map((course) => [course.id, course]));
    courseSelect.replaceChildren(new Option("全部课程", ""));
    for (const course of allData.courses) {
        courseSelect.add(new Option(course.subject_name + " · " + course.title, String(course.id)));
    }
    segmentSelect.replaceChildren(new Option("全部段", ""));
    for (const segment of allData.segments) {
        const course = coursesById.get(segment.course_id);
        segmentSelect.add(new Option(
            course.subject_name + " · " + course.title + " · " + segment.title,
            String(segment.id),
        ));
    }

    const steps = new Map();
    for (const task of allData.tasks) {
        if (!steps.has(task.step_id)) {
            steps.set(task.step_id, task.name);
        }
    }
    const nameCounts = new Map();
    for (const name of steps.values()) {
        nameCounts.set(name, (nameCounts.get(name) || 0) + 1);
    }
    stepSelect.replaceChildren(new Option("全部环节", ""));
    for (const [id, name] of steps) {
        const label = nameCounts.get(name) > 1 ? name + " · 环节 " + id : name;
        stepSelect.add(new Option(label, String(id)));
    }

    courseSelect.value = allData.courses.some((course) => String(course.id) === selectedCourse) ? selectedCourse : "";
    segmentSelect.value = allData.segments.some((segment) => String(segment.id) === selectedSegment) ? selectedSegment : "";
    stepSelect.value = steps.has(Number(selectedStep)) ? selectedStep : "";
    selectedCourse = courseSelect.value;
    selectedSegment = segmentSelect.value;
    selectedStep = stepSelect.value;
    courseSelect.disabled = false;
    segmentSelect.disabled = false;
    stepSelect.disabled = false;
    const taskIds = new Set(allData.tasks.map((task) => task.id));
    for (const id of selectedTaskIds) {
        if (!taskIds.has(id)) {
            selectedTaskIds.delete(id);
        }
    }
    updateBatchSelection();
}

function filteredData() {
    let courses = selectedCourse
        ? allData.courses.filter((course) => String(course.id) === selectedCourse)
        : allData.courses;
    let segments = allData.segments.filter((segment) =>
        (!selectedCourse || String(segment.course_id) === selectedCourse) &&
        (!selectedSegment || String(segment.id) === selectedSegment)
    );
    let tasks = allData.tasks.filter((task) =>
        (!selectedCourse || String(task.course_id) === selectedCourse) &&
        (!selectedSegment || String(task.segment_id) === selectedSegment) &&
        (!selectedStep || String(task.step_id) === selectedStep)
    );

    if (selectedStep || selectedSegment) {
        const matchingSegments = new Set(tasks.map((task) => task.segment_id));
        segments = segments.filter((segment) =>
            (!selectedStep || matchingSegments.has(segment.id)) &&
            (!selectedSegment || String(segment.id) === selectedSegment)
        );
        if (!selectedCourse) {
            const matchingCourses = new Set(segments.map((segment) => segment.course_id));
            courses = courses.filter((course) => matchingCourses.has(course.id));
        }
    }
    return { courses, segments, tasks };
}

function renderFilteredTimeline(focusStart) {
    if (!allData) {
        return;
    }
    renderTimeline(filteredData(), focusStart);
    status.hidden = true;
}

export async function showGantt(focusStart) {
    const request = Symbol();
    activeRequest = request;
    timeline.hidden = true;
    courseSelect.disabled = true;
    segmentSelect.disabled = true;
    stepSelect.disabled = true;
    if (batchButton) {
        batchButton.disabled = true;
    }
    showStatus("正在加载课程…");
    try {
        const [courses, segments, tasks] = await Promise.all([
            getAll("/api/courses", "courses"),
            getAll("/api/segments", "segments"),
            getAll("/api/tasks", "tasks"),
        ]);
        if (activeRequest !== request) {
            return;
        }
        allData = { courses, segments, tasks };
        populateFilters();
        if (!courses.length) {
            timeline.hidden = true;
            showStatus("暂无课程。");
            return;
        }
        renderFilteredTimeline(focusStart);
    } catch (error) {
        if (activeRequest === request) {
            showStatus(error.message, () => showGantt());
        }
    }
}

courseSelect.addEventListener("change", () => {
    selectedCourse = courseSelect.value;
    if (selectedCourse && selectedSegment && !allData.segments.some((segment) =>
        String(segment.id) === selectedSegment && String(segment.course_id) === selectedCourse
    )) {
        selectedSegment = "";
        segmentSelect.value = "";
    }
    renderFilteredTimeline();
});
segmentSelect.addEventListener("change", () => {
    selectedSegment = segmentSelect.value;
    if (selectedSegment) {
        const segment = allData.segments.find((item) => String(item.id) === selectedSegment);
        selectedCourse = String(segment.course_id);
        courseSelect.value = selectedCourse;
    }
    renderFilteredTimeline();
});
stepSelect.addEventListener("change", () => {
    selectedStep = stepSelect.value;
    renderFilteredTimeline();
});
timeline.addEventListener("change", (event) => {
    const checkbox = event.target.closest("[data-gantt-select]");
    if (!checkbox) {
        return;
    }
    const id = Number(checkbox.dataset.ganttSelect);
    if (checkbox.checked) {
        selectedTaskIds.add(id);
    } else {
        selectedTaskIds.delete(id);
    }
    updateBatchSelection();
});
if (clearSelectionButton) {
    clearSelectionButton.addEventListener("click", () => {
        selectedTaskIds.clear();
        if (initialized) {
            gantt.render();
        }
        updateBatchSelection();
    });
}
scaleSelect.addEventListener("change", () => {
    if (!allData || !initialized) {
        return;
    }
    const date = gantt.dateFromPos(gantt.getScrollState().x);
    applyScale(scaleSelect.value);
    timeline.style.height = Math.max(420, gantt.getTaskCount() * 34 + gantt.config.scale_height + 8) + "px";
    gantt.render();
    gantt.setSizes();
    if (date) {
        gantt.showDate(date);
    }
});

let schedule;

function openSchedule(options) {
    if (dialog.open) {
        return;
    }
    schedule = options;
    const form = dialog.querySelector("form");
    form.reset();
    form.querySelector(".form-error").hidden = true;
    const title = options.editDuration ? "调整理论用时" : options.batch ? "批量排期" : "设置排期";
    document.querySelector("#gantt-schedule-title").textContent = title;
    document.querySelector("#gantt-schedule-target").textContent = options.title || "";
    document.querySelector("#gantt-schedule-target").hidden = !options.title;
    document.querySelector("#gantt-start-fields").hidden = Boolean(options.editDuration);
    document.querySelector("#gantt-duration-field").hidden = !options.editDuration;
    form.elements.date.disabled = Boolean(options.editDuration);
    form.elements.time.disabled = Boolean(options.editDuration);
    form.elements.duration_hours.disabled = !options.editDuration;
    form.elements.duration_hours.value = options.editDuration ? options.task.duration_hours : "";
    const [date, time] = (options.start || defaultStart()).split(" ");
    form.elements.date.value = date;
    form.elements.time.value = time.slice(0, 2) + ":00";
    dialog.showModal();
}

if (canSchedule) {
    const form = dialog.querySelector("form");
    const errorMessage = form.querySelector(".form-error");
    const save = form.querySelector('[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");

    batchButton.addEventListener("click", () => {
        const tasks = selectedTasks();
        const sameStep = tasks.length >= 2 && tasks.every((task) => task.step_id === tasks[0].step_id);
        const differentSegments = new Set(tasks.map((task) => task.segment_id)).size === tasks.length;
        if (sameStep && differentSegments) {
            openSchedule({
                batch: true,
                taskIds: tasks.map((task) => task.id),
                title: tasks.length + " 个“" + tasks[0].name + "”环节，按勾选顺序连续排期",
            });
        }
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (save.disabled) {
            event.preventDefault();
        }
    });

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        errorMessage.hidden = true;
        if (schedule.batch && schedule.taskIds.length < 2) {
            errorMessage.textContent = "请选择要排期的段。";
            errorMessage.hidden = false;
            return;
        }
        save.disabled = true;
        cancel.disabled = true;
        const start = form.elements.date.value + " " + form.elements.time.value;
        let body = { start };
        let path;
        let method = "POST";
        if (schedule.editDuration) {
            path = "/api/tasks/" + schedule.task.id;
            method = "PATCH";
            body = { duration_hours: Number(form.elements.duration_hours.value) };
        } else if (schedule.batch) {
            path = "/api/tasks/batch/schedule";
            body.task_ids = schedule.taskIds;
        } else if (schedule.segment) {
            path = "/api/schedule/segment";
            body.segment_id = schedule.segment.id;
        } else {
            path = "/api/schedule/task";
            body.task_id = schedule.task.id;
        }

        try {
            const result = await apiFetch(path, { method, body });
            dialog.close();
            showToast(schedule.editDuration ? "理论用时已保存。" : "排期已保存。");
            const focusStart = schedule.editDuration ? result.task?.plan_start_at : result.tasks?.[0]?.plan_start_at;
            await showGantt(focusStart);
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
        } finally {
            save.disabled = false;
            cancel.disabled = false;
        }
    });
}
