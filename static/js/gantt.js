import { apiFetch, showToast } from "./api.js";
import { openTaskDetail, taskWarnings } from "./task-detail.js";

const directory = document.querySelector("#gantt-directory");
const timeline = document.querySelector("#gantt-timeline");
const courseSelect = document.querySelector("#gantt-course");
const scaleSelect = document.querySelector("#gantt-scale");
const batchButton = document.querySelector("#gantt-batch");
const status = document.querySelector("#gantt-status");
const unscheduledPanel = document.querySelector("#gantt-unscheduled");
const unscheduledList = document.querySelector("#gantt-unscheduled-list");
const dialog = document.querySelector("#gantt-schedule-dialog");
const canSchedule = directory.dataset.canSchedule === "true";
const gantt = window.dhtmlxgantt?.gantt;

let selectedCourse;
let courseData;
let activeRequest;
let initialized = false;
let launchMarker;
let draggedTaskId;

function escapeHtml(value) {
    const node = document.createElement("span");
    node.textContent = value;
    return node.innerHTML;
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

function scheduleOptions(row) {
    if (row.scheduleKind === "task") {
        const task = row.task;
        return { task, title: task.segment_title + " · " + task.name, start: task.plan_start_at };
    }

    const segment = courseData.segments.find((item) => item.id === row.recordId);
    const first = courseData.tasks.find((item) => item.segment_id === segment.id && !item.is_temp);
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
        if (event.target.closest("[data-gantt-detail]")) {
            openTaskDetail(row.task.id, () => {
                if (!directory.hidden) {
                    selectCourse(selectedCourse);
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
    const dates = data.tasks.filter((task) => task.plan_start_at && task.plan_end_at)
        .flatMap((task) => [parseWallTime(task.plan_start_at), parseWallTime(task.plan_end_at)]);
    if (!dates.length) {
        dates.push(parseWallTime(defaultStart()));
    }
    const launchDate = data.course.launch_date && parseWallTime(data.course.launch_date + " 00:00");
    if (launchDate) {
        dates.push(launchDate);
    }
    const first = new Date(Math.min(...dates));
    const last = new Date(Math.max(...dates));
    first.setHours(0, 0, 0, 0);
    last.setHours(0, 0, 0, 0);
    first.setDate(first.getDate() - 2);
    last.setDate(last.getDate() + 8);
    return { first, last, launchDate };
}

function renderTimeline(data, focusStart) {
    timeline.hidden = false;
    ensureTimeline();
    const scroll = gantt.getScrollState();
    gantt.clearAll();
    const { course, segments, tasks } = data;
    const courseId = "course-" + course.id;
    const rows = [
        { id: courseId, text: course.title, type: gantt.config.types.project, open: true, readonly: true },
        ...segments.map((segment) => ({
            id: "segment-" + segment.id,
            parent: courseId,
            text: segment.title,
            type: gantt.config.types.project,
            open: true,
            readonly: true,
            scheduleKind: "segment",
            recordId: segment.id,
        })),
        ...tasks.map((task) => {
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
        }),
    ];

    const { first, last, launchDate } = timelineDates(data);
    gantt.config.start_date = first;
    gantt.config.end_date = last;
    if (launchMarker) {
        gantt.deleteMarker(launchMarker);
        launchMarker = undefined;
    }
    if (launchDate) {
        launchMarker = gantt.addMarker({
            start_date: launchDate,
            css: "gantt-launch",
            text: "上架日",
            title: "目标上架日 " + course.launch_date,
        });
    }
    gantt.parse({ data: rows });
    if (focusStart) {
        gantt.showDate(parseWallTime(focusStart));
    } else {
        gantt.scrollTo(scroll.x, scroll.y);
    }
}

function renderUnscheduled(tasks) {
    unscheduledList.replaceChildren();
    for (const task of tasks) {
        if (task.plan_start_at && task.plan_end_at) {
            continue;
        }
        const item = document.createElement("li");
        const label = task.segment_title + " · " + task.name;
        if (canSchedule && !task.is_temp) {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "text-button";
            button.draggable = true;
            button.textContent = label;
            button.addEventListener("click", () => openSchedule({ task, title: label }));
            button.addEventListener("dragstart", (event) => {
                draggedTaskId = task.id;
                event.dataTransfer.setData("text/plain", String(task.id));
                event.dataTransfer.effectAllowed = "move";
                timeline.querySelector(".gantt_task")?.classList.add("gantt-drop-zone");
            });
            button.addEventListener("dragend", clearDrop);
            item.append(button);
        } else {
            item.textContent = label;
        }
        unscheduledList.append(item);
    }
    unscheduledPanel.hidden = unscheduledList.childElementCount === 0;
}

function clearDrop() {
    draggedTaskId = undefined;
    timeline.querySelector(".gantt_task")?.classList.remove("gantt-drop-zone");
}

function allowDrop(event) {
    return draggedTaskId !== undefined && event.target.closest(".gantt_task");
}

timeline.addEventListener("dragover", (event) => {
    if (allowDrop(event)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
    }
});

timeline.addEventListener("drop", (event) => {
    const viewport = allowDrop(event);
    if (!viewport) {
        return;
    }
    event.preventDefault();
    const task = courseData.tasks.find((item) => item.id === draggedTaskId);
    clearDrop();
    if (!task) {
        return;
    }

    const x = event.clientX - viewport.getBoundingClientRect().left + gantt.getScrollState().x;
    const date = gantt.dateFromPos(x);
    if (!date) {
        return;
    }
    date.setMinutes(0, 0, 0);
    openSchedule({
        task,
        title: task.segment_title + " · " + task.name,
        start: datePart(date) + " " + timePart(date),
    });
});

async function selectCourse(id, focusStart) {
    selectedCourse = id;
    courseData = undefined;
    const request = Symbol();
    activeRequest = request;
    timeline.hidden = true;
    unscheduledPanel.hidden = true;
    if (batchButton) {
        batchButton.disabled = true;
    }
    if (!id) {
        showStatus("请选择课程。");
        return;
    }

    showStatus("正在加载排期…");
    try {
        const [{ course }, segments, tasks] = await Promise.all([
            apiFetch("/api/courses/" + id),
            getAll("/api/segments", "segments", { course_id: id }),
            getAll("/api/tasks", "tasks", { course_id: id }),
        ]);
        if (activeRequest !== request) {
            return;
        }
        courseData = { course, segments, tasks };
        renderTimeline(courseData, focusStart);
        renderUnscheduled(tasks);
        status.hidden = true;
        if (batchButton) {
            batchButton.disabled = !tasks.some((task) => !task.is_temp);
        }
    } catch (error) {
        if (activeRequest === request) {
            showStatus(error.message, () => selectCourse(id, focusStart));
        }
    }
}

export async function showGantt() {
    const request = Symbol();
    activeRequest = request;
    timeline.hidden = true;
    unscheduledPanel.hidden = true;
    courseSelect.disabled = true;
    if (batchButton) {
        batchButton.disabled = true;
    }
    showStatus("正在加载课程…");
    try {
        const courses = await getAll("/api/courses", "courses");
        if (activeRequest !== request) {
            return;
        }
        courseSelect.replaceChildren(new Option("选择课程", ""));
        for (const course of courses) {
            courseSelect.add(new Option(course.subject_name + " · " + course.title, String(course.id)));
        }
        if (!courses.length) {
            showStatus("暂无课程。");
            return;
        }
        courseSelect.disabled = false;
        const course = courses.find((item) => item.id === selectedCourse) || courses[0];
        courseSelect.value = String(course.id);
        await selectCourse(course.id);
    } catch (error) {
        if (activeRequest === request) {
            showStatus(error.message, showGantt);
        }
    }
}

courseSelect.addEventListener("change", () => selectCourse(Number(courseSelect.value)));
scaleSelect.addEventListener("change", () => {
    if (!courseData || !initialized) {
        return;
    }
    const date = gantt.dateFromPos(gantt.getScrollState().x);
    applyScale(scaleSelect.value);
    gantt.render();
    if (date) {
        gantt.showDate(date);
    }
});

let schedule;
let batchRequest;
let orderedTaskIds = [];

function openSchedule(options) {
    if (dialog.open) {
        return;
    }
    schedule = options;
    const form = dialog.querySelector("form");
    form.reset();
    form.querySelector(".form-error").hidden = true;
    const title = options.editDuration ? "调整理论用时" : options.batch ? "同环节批量排期" : "设置排期";
    document.querySelector("#gantt-schedule-title").textContent = title;
    document.querySelector("#gantt-schedule-target").textContent = options.title || "";
    document.querySelector("#gantt-schedule-target").hidden = !options.title;
    document.querySelector("#gantt-batch-fields").hidden = !options.batch;
    document.querySelector("#gantt-start-fields").hidden = Boolean(options.editDuration);
    document.querySelector("#gantt-duration-field").hidden = !options.editDuration;
    form.elements.date.disabled = Boolean(options.editDuration);
    form.elements.time.disabled = Boolean(options.editDuration);
    form.elements.duration_hours.disabled = !options.editDuration;
    form.elements.duration_hours.value = options.editDuration ? options.task.duration_hours : "";
    if (options.batch) {
        initializeBatch();
    }
    const [date, time] = (options.start || defaultStart()).split(" ");
    form.elements.date.value = date;
    form.elements.time.value = time.slice(0, 2) + ":00";
    dialog.showModal();
}

async function updateBatchChoices() {
    const stepId = Number(document.querySelector("#gantt-batch-step").value);
    const choices = document.querySelector("#gantt-batch-choices");
    const status = document.querySelector("#gantt-batch-status");
    const request = Symbol();
    batchRequest = request;
    choices.replaceChildren();
    orderedTaskIds = [];
    status.hidden = false;
    status.textContent = "正在加载同一环节的段…";

    let candidates;
    try {
        candidates = await getAll("/api/tasks", "tasks", { step_id: stepId });
    } catch (error) {
        if (batchRequest === request) {
            status.textContent = error.message + " ";
            const retry = document.createElement("button");
            retry.className = "text-button";
            retry.type = "button";
            retry.textContent = "重试";
            retry.addEventListener("click", updateBatchChoices);
            status.append(retry);
        }
        return;
    }
    if (batchRequest !== request || !dialog.open) {
        return;
    }

    status.hidden = true;
    for (const task of candidates.filter((item) => !item.is_temp)) {
        const label = document.createElement("label");
        label.className = "check-field";
        const check = document.createElement("input");
        check.type = "checkbox";
        check.value = task.id;
        const sequence = document.createElement("span");
        check.addEventListener("change", () => {
            orderedTaskIds = orderedTaskIds.filter((id) => id !== task.id);
            if (check.checked) {
                orderedTaskIds.push(task.id);
            }
            for (const choice of choices.children) {
                const index = orderedTaskIds.indexOf(Number(choice.querySelector("input").value));
                choice.querySelector("[data-sequence]").textContent = index < 0 ? "" : (index + 1) + " · ";
            }
        });
        sequence.dataset.sequence = "";
        sequence.setAttribute("aria-hidden", "true");
        const description = task.course_id === selectedCourse
            ? task.segment_title
            : task.course_title + " · " + task.segment_title;
        label.append(check, sequence, description);
        choices.append(label);
    }
}

function initializeBatch() {
    const groups = new Map();
    for (const task of courseData.tasks) {
        if (!task.is_temp && !groups.has(task.step_id)) {
            groups.set(task.step_id, task);
        }
    }
    const steps = document.querySelector("#gantt-batch-step");
    steps.replaceChildren(...Array.from(groups.values(), (task) =>
        new Option(task.name + " · " + task.segment_title, String(task.step_id))
    ));
    updateBatchChoices();
}

if (canSchedule) {
    const form = dialog.querySelector("form");
    const errorMessage = form.querySelector(".form-error");
    const save = form.querySelector('[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");

    batchButton.addEventListener("click", () => openSchedule({ batch: true }));
    document.querySelector("#gantt-batch-step").addEventListener("change", updateBatchChoices);
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => { batchRequest = undefined; });
    dialog.addEventListener("cancel", (event) => {
        if (save.disabled) {
            event.preventDefault();
        }
    });

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        errorMessage.hidden = true;
        if (schedule.batch && !orderedTaskIds.length) {
            errorMessage.textContent = "请选择要排期的段。";
            errorMessage.hidden = false;
            return;
        }
        save.disabled = true;
        cancel.disabled = true;
        const courseId = selectedCourse;
        const courseTaskIds = new Set(courseData.tasks.map((task) => task.id));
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
            body.task_ids = orderedTaskIds;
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
            if (selectedCourse === courseId) {
                const focusStart = schedule.editDuration
                    ? result.task?.plan_start_at
                    : result.tasks?.find((task) => courseTaskIds.has(task.id))?.plan_start_at;
                await selectCourse(courseId, focusStart);
            }
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
        } finally {
            save.disabled = false;
            cancel.disabled = false;
        }
    });
}
