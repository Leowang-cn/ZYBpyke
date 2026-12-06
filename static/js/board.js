import { apiFetch, showToast } from "./api.js";
import { openTaskDetail, taskStatusLabels, taskWarnings } from "./task-detail.js";
import { confirmTaskRollback } from "./task-rollback.js";

const directory = document.querySelector("#board-directory");
const board = document.querySelector("#board-columns");
const coursePicker = document.querySelector("#board-course");
const status = document.querySelector("#board-status");
const columns = Array.from(board.querySelectorAll("[data-status]"), (element) => ({
    element,
    state: element.dataset.status,
    cards: element.querySelector(".board-cards"),
    status: element.querySelector(".board-column-status"),
    pagination: element.querySelector(".board-pagination"),
    previous: element.querySelector("[data-previous]"),
    next: element.querySelector("[data-next]"),
    page: 1,
}));

const statusActions = {
    pending: { in_progress: "开始" },
    in_progress: { done: "标记完成", blocked: "设为阻塞" },
    blocked: { in_progress: "继续" },
    done: { in_progress: "返工" },
};

let coursesRequest;
let draggedTask;
let mutationInProgress = false;

function actionButton(label, onClick, accessibleLabel = label) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "text-button";
    button.textContent = label;
    button.setAttribute("aria-label", accessibleLabel);
    button.addEventListener("click", onClick);
    return button;
}

function showStatus(region, message, action) {
    region.hidden = !message;
    region.textContent = message;
    if (action) {
        region.append(" ", action);
    }
}

function refreshVisibleBoard() {
    if (!directory.hidden) {
        return refreshBoard();
    }
}

function reportFailure(error) {
    const blockerId = error.data?.blocker_task_id;
    const action = blockerId && actionButton("查看卡点任务", () => openTaskDetail(blockerId, refreshVisibleBoard));
    showStatus(status, error.message, action);
    showToast(error.message);
}

function setMutationState(saving) {
    mutationInProgress = saving;
    board.setAttribute("aria-busy", String(saving));
    board.querySelectorAll("[data-change-status]").forEach((button) => { button.disabled = saving; });
}

async function changeStatus(task, nextStatus) {
    if (mutationInProgress || !task.can_change_status || !statusActions[task.status][nextStatus]) {
        return;
    }
    setMutationState(true);
    showStatus(status, "");
    try {
        const path = "/api/tasks/" + task.id + "/status";
        const body = { status: nextStatus };
        const result = task.status === "done"
            ? await confirmTaskRollback({
                path, body,
                title: "确认返工",
                target: [task.course_title, task.segment_title, task.name].join(" · "),
                confirmLabel: "确认返工",
            })
            : await apiFetch(path, { method: "POST", body });
        if (result) {
            showToast(task.name + "已移至「" + taskStatusLabels[nextStatus] + "」。");
            await refreshVisibleBoard();
            const movedCard = board.querySelector('[data-task-id="' + task.id + '"] .board-card-title');
            movedCard?.focus({ preventScroll: true });
        }
    } catch (error) {
        reportFailure(error);
        if (error.status === 409 && !error.data?.blocker_task_id) {
            await refreshVisibleBoard();
        }
    } finally {
        setMutationState(false);
    }
}

function clearDrag() {
    draggedTask = undefined;
    board.querySelector("[data-dragging]")?.removeAttribute("data-dragging");
    for (const { element } of columns) {
        element.removeAttribute("data-drop-available");
        element.removeAttribute("data-drop-active");
    }
}

function startDrag(event, task, card) {
    if (mutationInProgress) {
        event.preventDefault();
        return;
    }
    draggedTask = task;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(task.id));
    card.setAttribute("data-dragging", "");
    for (const { element, state } of columns) {
        if (statusActions[task.status][state]) {
            element.setAttribute("data-drop-available", "");
        }
    }
}

function metaRow(label, value) {
    const row = document.createElement("div");
    const field = document.createElement("dt");
    const content = document.createElement("dd");
    field.textContent = label;
    content.textContent = value;
    row.append(field, content);
    return row;
}

function renderCard(task) {
    const card = document.createElement("li");
    card.className = "board-card";
    card.dataset.taskId = task.id;

    const name = task.name + (task.is_temp ? "（临时）" : "");
    const title = actionButton(name, () => openTaskDetail(task.id, refreshVisibleBoard), "查看「" + name + "」详情");
    title.classList.add("board-card-title");
    const context = document.createElement("p");
    context.className = "board-card-context";
    context.textContent = [task.course_title, task.segment_title].join(" · ");
    const meta = document.createElement("dl");
    meta.className = "board-card-meta";
    const skills = [task.primary_skill_name, ...task.participant_skill_names].filter(Boolean);
    const plan = task.plan_start_at && task.plan_end_at
        ? task.plan_start_at + "\n至 " + task.plan_end_at
        : "未排期";
    meta.append(
        metaRow("工种", skills.join("、") || "—"),
        metaRow("主责", task.primary_assignee_name || "未指派"),
        metaRow("计划", plan),
        metaRow("交付物", task.has_deliverable ? "已填写" : "待填写"),
    );
    card.append(context, title, meta);

    const warnings = taskWarnings(task);
    if (warnings.length) {
        const alerts = document.createElement("div");
        alerts.className = "board-card-alerts";
        for (const warning of warnings) {
            const label = document.createElement("span");
            label.className = "board-card-alert";
            label.textContent = warning;
            alerts.append(label);
        }
        card.append(alerts);
    }
    if (task.can_change_status) {
        card.draggable = true;
        card.addEventListener("dragstart", (event) => startDrag(event, task, card));
        card.addEventListener("dragend", clearDrag);
        const actions = document.createElement("div");
        actions.className = "board-card-actions";
        for (const [target, label] of Object.entries(statusActions[task.status])) {
            const button = actionButton(label, () => changeStatus(task, target), label + "「" + name + "」");
            button.dataset.changeStatus = target;
            button.disabled = mutationInProgress;
            actions.append(button);
        }
        card.append(actions);
    }
    return card;
}

async function loadColumn(column, page = column.page) {
    const request = Symbol();
    column.request = request;
    const query = new URLSearchParams({ page, status: column.state });
    if (coursePicker.value) {
        query.set("course_id", coursePicker.value);
    }
    column.cards.replaceChildren();
    column.pagination.hidden = true;
    showStatus(column.status, "正在加载…");
    try {
        const result = await apiFetch("/api/tasks?" + query);
        if (column.request !== request) {
            return;
        }
        if (page > 1 && result.tasks.length === 0) {
            return loadColumn(column, page - 1);
        }
        column.page = page;
        column.cards.replaceChildren(...result.tasks.map(renderCard));
        showStatus(column.status, result.tasks.length ? "" : "暂无任务。");
        column.previous.disabled = page === 1;
        column.next.disabled = !result.has_more;
        column.pagination.hidden = page === 1 && !result.has_more;
    } catch (error) {
        if (column.request === request) {
            showStatus(column.status, error.message, actionButton("重试", () => loadColumn(column, page)));
        }
    }
}

function refreshBoard(reset = false) {
    clearDrag();
    return Promise.all(columns.map((column) => loadColumn(column, reset ? 1 : column.page)));
}

export async function showBoard() {
    const request = Symbol();
    coursesRequest = request;
    coursePicker.disabled = true;
    board.hidden = true;
    showStatus(status, "正在加载课程…");
    try {
        const courses = [];
        let page = 1;
        let result;
        do {
            result = await apiFetch("/api/courses?page=" + page);
            if (coursesRequest !== request) {
                return;
            }
            courses.push(...result.courses);
            page += 1;
        } while (result.has_more);
        const selection = coursePicker.value;
        coursePicker.replaceChildren(new Option("全部课程", ""), ...courses.map(
            (course) => new Option(course.subject_name + " · " + course.title, course.id),
        ));
        if (courses.some((course) => String(course.id) === selection)) {
            coursePicker.value = selection;
        }
        coursePicker.disabled = courses.length === 0;
        board.hidden = false;
        showStatus(status, "");
        await refreshBoard(selection !== coursePicker.value);
    } catch (error) {
        if (coursesRequest === request) {
            showStatus(status, error.message, actionButton("重试", showBoard));
        }
    }
}

coursePicker.addEventListener("change", () => {
    showStatus(status, "");
    refreshBoard(true);
});

for (const column of columns) {
    const { element, state, previous, next } = column;
    previous.addEventListener("click", () => loadColumn(column, column.page - 1));
    next.addEventListener("click", () => loadColumn(column, column.page + 1));
    element.addEventListener("dragover", (event) => {
        if (!draggedTask || !statusActions[draggedTask.status][state]) {
            return;
        }
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        element.setAttribute("data-drop-active", "");
    });
    element.addEventListener("dragleave", (event) => {
        if (!element.contains(event.relatedTarget)) {
            element.removeAttribute("data-drop-active");
        }
    });
    element.addEventListener("drop", (event) => {
        if (!draggedTask || !statusActions[draggedTask.status][state]) {
            return;
        }
        event.preventDefault();
        const task = draggedTask;
        clearDrag();
        changeStatus(task, state);
    });
}
