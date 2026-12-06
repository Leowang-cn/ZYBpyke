import { apiFetch, showToast } from "./api.js";
import { openTaskDetail } from "./task-detail.js";

const directory = document.querySelector("#calendar-directory");
const filters = document.querySelector("#calendar-filters");
const kindSelect = filters.elements.kind;
const resourceSelect = filters.elements.resource;
const status = document.querySelector("#calendar-status");
const results = document.querySelector("#calendar-results");
const rows = results.querySelector("tbody");
const pending = document.querySelector("#calendar-pending");
const pendingCount = document.querySelector("#calendar-pending-count");
const pendingTasks = document.querySelector("#calendar-pending-tasks");
const dayDialog = document.querySelector("#calendar-day-dialog");
const settingsDialog = document.querySelector("#calendar-settings-dialog");
const settingsButton = document.querySelector("#calendar-edit-settings");
const shanghaiDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" });
const weekday = new Intl.DateTimeFormat("zh-CN", { weekday: "short", timeZone: "UTC" });
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const dayMillis = 86_400_000;

let activeRequest;
let loadedKind;
let dayEdit;
const selectedResources = new Map();

function detail(content, className = "calendar-row-detail") {
    const item = document.createElement("span");
    item.className = className;
    item.textContent = content;
    return item;
}

function button(label, action) {
    const result = document.createElement("button");
    result.type = "button";
    result.className = "text-button";
    result.textContent = label;
    result.addEventListener("click", action);
    return result;
}

function taskLink(task) {
    const label = [task.course_title, task.segment_title, task.name].filter(Boolean).join(" · ");
    const link = button(label, () => openTaskDetail(task.id, loadCalendar));
    link.classList.add("calendar-task-link");
    return link;
}

function hours(value) {
    return numberFormat.format(value) + " 小时";
}

function times(windows) {
    return windows.map(({ start, end }) => start.slice(-5) + "–" + end.slice(-5)).join("、");
}

function showStatus(message, retry) {
    status.hidden = !message;
    status.textContent = message;
    if (retry) {
        status.append(" ", button("重试", retry));
    }
}

async function resourcesByKind(kind) {
    const resources = [];
    let page = 1;
    let hasMore;
    do {
        const query = new URLSearchParams({ kind, page });
        const data = await apiFetch("/api/resources?" + query);
        resources.push(...data.resources);
        hasMore = data.has_more;
        page += 1;
    } while (hasMore);
    return resources;
}

function renderResourceOptions(kind, resources) {
    const previous = selectedResources.get(kind);
    resourceSelect.replaceChildren(...resources.map((resource) =>
        new Option(resource.name + (resource.active ? "" : "（停用）"), resource.id)
    ));
    if (resources.some((resource) => String(resource.id) === previous)) {
        resourceSelect.value = previous;
    }
    if (!resources.length) {
        resourceSelect.add(new Option(kind === "person" ? "暂无人员" : "暂无录制棚", ""));
    }
    resourceSelect.disabled = !resources.length;
    loadedKind = kind;
}

function renderPending(tasks) {
    const dates = new Set();
    const entries = tasks.map((task) => {
        const item = document.createElement("li");
        task.dates.forEach((date) => dates.add(date));
        item.append(taskLink(task), detail(task.dates.join("、")));
        return item;
    });
    pendingTasks.replaceChildren(...entries);
    pendingCount.textContent = tasks.length ? "（" + tasks.length + "）" : "";
    pending.hidden = !tasks.length;
    return dates;
}

function renderDailyTasks(cell, dayLoad, needsReschedule) {
    const tasks = dayLoad?.tasks ?? [];
    const overlaps = dayLoad?.overlaps ?? [];
    const overlappingIds = new Set(overlaps.flat());
    const pendingIds = new Set(dayLoad?.needs_reschedule_task_ids);
    const badges = [];
    if (dayLoad?.overload > 0) {
        const label = dayLoad.overload < 0.01 ? "超载不足 0.01 小时" : "超 " + hours(dayLoad.overload);
        badges.push(detail(label, "calendar-alert"));
    }
    if (overlaps.length) {
        badges.push(detail(overlaps.length + " 对时段重叠", "calendar-alert"));
    }
    if (needsReschedule) {
        badges.push(detail("待重排", "calendar-alert"));
    }
    if (badges.length) {
        const alerts = document.createElement("div");
        alerts.className = "calendar-alerts";
        alerts.append(...badges);
        cell.append(alerts);
    }
    if (!tasks.length) {
        cell.append(detail("—"));
        return;
    }
    const list = document.createElement("ul");
    list.className = "calendar-task-list";
    for (const task of tasks) {
        const item = document.createElement("li");
        const slices = times(task.slices);
        const labels = [slices, hours(task.hours)];
        if (overlappingIds.has(task.id)) {
            labels.push("时段重叠");
        }
        if (pendingIds.has(task.id)) {
            labels.push("待重排");
        }
        item.append(taskLink(task), detail(labels.join(" · ")));
        list.append(item);
    }
    cell.append(list);
}

function renderCalendar(calendar, resourceCalendar, capacity) {
    const pendingDates = renderPending(calendar.needs_reschedule_tasks);
    const capacityByDay = new Map(capacity.days.map((day) => [day.date, day]));
    const overrideByDay = new Map(resourceCalendar.days.map((day) => [day.date, day]));
    const resource = resourceCalendar.resource;
    const fragment = document.createDocumentFragment();

    for (const day of calendar.days) {
        const dayLoad = capacityByDay.get(day.date);
        const override = overrideByDay.get(day.date);
        const row = document.createElement("tr");
        row.dataset.date = day.date;
        const dateCell = document.createElement("th");
        dateCell.scope = "row";
        dateCell.append(day.date, detail(weekday.format(new Date(day.date))));
        row.append(dateCell);

        const globalCell = row.insertCell();
        const windows = times(day.windows);
        globalCell.append(detail(windows || "休息日", "calendar-time"));
        const globalOverride = day.override_hours != null;
        globalCell.append(detail((globalOverride ? "覆盖 " : "默认 ") + hours(day.override_hours ?? day.hours)));
        if (day.note) {
            globalCell.append(detail(day.note));
        }
        if (dayDialog) {
            globalCell.append(button("编辑全局容量", () => openDay(day)));
        }

        const resourceCell = row.insertCell();
        if (resource) {
            resourceCell.append((override ? "覆盖 " : "默认 ") + hours(override?.hours ?? resource.daily_hours));
            if (override?.note) {
                resourceCell.append(detail(override.note));
            }
            if (dayDialog) {
                resourceCell.append(button("编辑资源覆盖", () => openDay(day, resource, override)));
            }
        } else {
            resourceCell.textContent = "—";
        }

        const loadCell = row.insertCell();
        if (dayLoad) {
            loadCell.append(detail(numberFormat.format(dayLoad.load) + " / " + hours(dayLoad.capacity), "calendar-time"));
        } else {
            loadCell.textContent = "—";
        }
        renderDailyTasks(row.insertCell(), dayLoad, pendingDates.has(day.date));
        fragment.append(row);
    }
    rows.replaceChildren(fragment);
}

async function loadCalendar({ refreshResources = false } = {}) {
    const request = Symbol();
    activeRequest = request;
    results.hidden = true;
    pending.hidden = true;

    const from = filters.elements.from.value;
    const to = filters.elements.to.value;
    const range = (Date.parse(to) - Date.parse(from)) / dayMillis;
    if (!Number.isFinite(range) || range < 0 || range >= 366) {
        showStatus("请选择不超过 366 天的日期范围，结束日期须等于或晚于开始日期。");
        return;
    }

    showStatus("正在加载资源日历…");
    const kind = kindSelect.value;
    try {
        if (refreshResources || loadedKind !== kind) {
            resourceSelect.disabled = true;
            const resources = await resourcesByKind(kind);
            if (activeRequest !== request) {
                return;
            }
            renderResourceOptions(kind, resources);
        }
        const dates = new URLSearchParams({ from, to });
        const id = resourceSelect.value;
        const capacityQuery = new URLSearchParams({ from, to, resource_id: id });
        const [calendar, resourceCalendar, capacity] = await Promise.all([
            apiFetch("/api/calendar/days?" + dates),
            id ? apiFetch("/api/calendar/resources/" + id + "?" + dates) : { days: [] },
            id ? apiFetch("/api/capacity?" + capacityQuery) : { days: [] },
        ]);
        if (activeRequest !== request) {
            return;
        }
        renderCalendar(calendar, resourceCalendar, capacity);
        showStatus("");
        results.hidden = false;
    } catch (error) {
        if (activeRequest === request) {
            showStatus(error.message, () => loadCalendar({ refreshResources }));
        }
    }
}

export function showCalendar() {
    if (!filters.elements.from.value && !filters.elements.to.value) {
        const today = shanghaiDate.format();
        filters.elements.from.value = today;
        filters.elements.to.value = new Date(Date.parse(today) + 6 * dayMillis).toISOString().slice(0, 10);
    }
    return loadCalendar({ refreshResources: true });
}

kindSelect.addEventListener("change", () => loadCalendar());
resourceSelect.addEventListener("change", () => {
    selectedResources.set(kindSelect.value, resourceSelect.value);
    loadCalendar();
});
filters.addEventListener("submit", (event) => {
    event.preventDefault();
    loadCalendar();
});

function openDay(day, resource, override) {
    const form = dayDialog.querySelector("form");
    dayEdit = {
        date: day.date,
        path: resource ? "/api/calendar/resources/" + resource.id : "/api/calendar/days",
    };
    form.querySelector("h2").textContent = resource ? "编辑资源日覆盖" : "编辑全局日容量";
    form.querySelector("[data-target]").textContent = day.date + (resource ? " · " + resource.name : "");
    form.querySelector("#calendar-day-help").textContent = resource
        ? "填 0 表示资源当天不可用。"
        : "填 0 设为休息日。为周末填写可用工时可安排调休。";
    form.elements.hours.value = resource ? override?.hours ?? resource.daily_hours : day.override_hours ?? day.hours;
    form.elements.note.value = resource ? override?.note ?? "" : day.note;
    form.querySelector("[data-reset]").hidden = resource ? !override : day.override_hours == null;
    form.querySelector(".form-error").hidden = true;
    dayDialog.showModal();
}

async function saveCalendar(dialog, path, method, body) {
    const errorMessage = dialog.querySelector(".form-error");
    const controls = dialog.querySelectorAll("button");
    errorMessage.hidden = true;
    controls.forEach((control) => { control.disabled = true; });
    try {
        await apiFetch(path, { method, body });
        dialog.close();
        showToast("日历配置已保存。");
        await loadCalendar();
    } catch (error) {
        errorMessage.textContent = error.message;
        errorMessage.hidden = false;
    } finally {
        controls.forEach((control) => { control.disabled = false; });
    }
}

function allowDialogCancellation(dialog) {
    dialog.querySelector("[data-cancel]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (dialog.querySelector("[data-cancel]").disabled) {
            event.preventDefault();
        }
    });
}

if (dayDialog && settingsDialog) {
    allowDialogCancellation(dayDialog);
    allowDialogCancellation(settingsDialog);

    const dayForm = dayDialog.querySelector("form");
    dayForm.querySelector("[data-reset]").addEventListener("click", () => {
        saveCalendar(dayDialog, dayEdit.path, "PUT", { date: dayEdit.date, hours: null });
    });
    dayForm.addEventListener("submit", (event) => {
        event.preventDefault();
        saveCalendar(dayDialog, dayEdit.path, "PUT", {
            date: dayEdit.date,
            hours: dayForm.elements.hours.valueAsNumber,
            note: dayForm.elements.note.value,
        });
    });

    const settingsForm = settingsDialog.querySelector("form");
    const inputs = settingsForm.querySelectorAll("input[name]");
    let initialSettings;
    settingsButton.addEventListener("click", async () => {
        settingsButton.disabled = true;
        settingsForm.querySelector(".form-error").hidden = true;
        try {
            const { settings } = await apiFetch("/api/settings");
            if (!directory.hidden) {
                initialSettings = settings;
                inputs.forEach((input) => {
                    input.value = settings[input.name];
                });
                settingsDialog.showModal();
            }
        } catch (error) {
            showToast(error.message);
        } finally {
            settingsButton.disabled = false;
        }
    });
    settingsForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const body = {};
        inputs.forEach((input) => {
            const value = input.type === "number" ? input.valueAsNumber : input.value;
            if (value !== initialSettings[input.name]) {
                body[input.name] = value;
            }
        });
        if (Object.keys(body).length) {
            saveCalendar(settingsDialog, "/api/settings", "PATCH", body);
        } else {
            settingsDialog.close();
        }
    });
}
