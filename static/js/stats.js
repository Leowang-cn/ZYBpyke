import { apiFetch, listChoices } from "./api.js";

const subject = document.querySelector("#stats-subject");
const course = document.querySelector("#stats-course");
const segment = document.querySelector("#stats-segment");
const scopes = [
    { scope: "subject", label: "学科", select: subject, nameKey: "name" },
    { scope: "course", label: "课程", select: course, nameKey: "title", parent: subject, parentKey: "subject_id" },
    { scope: "segment", label: "段", select: segment, nameKey: "title", parent: course, parentKey: "course_id" },
];
const filterStatus = document.querySelector("#stats-filter-status");
const status = document.querySelector("#stats-status");
const result = document.querySelector("#stats-result");
const title = document.querySelector("#stats-title");
const total = document.querySelector("#stats-total");
const rate = document.querySelector("#stats-completion-rate");
const overdue = document.querySelector("#stats-overdue-count");
const overdueMetric = document.querySelector("#stats-overdue-metric");
const schedule = document.querySelector("#stats-schedule");
const empty = document.querySelector("#stats-empty");
const launch = document.querySelector("#stats-launch-date");
const planned = document.querySelector("#stats-planned-date");
const actual = document.querySelector("#stats-actual-date");
const plannedWarning = document.querySelector("#stats-planned-warning");
const actualWarning = document.querySelector("#stats-actual-warning");
const counts = new Map(Array.from(result.querySelectorAll("[data-stats-state]"), (item) => [
    item.dataset.statsState, item.querySelector("dd"),
]));
const bars = new Map(Array.from(result.querySelectorAll("[data-stats-bar]"), (item) => [
    item.dataset.statsBar, item,
]));

const numbers = new Intl.NumberFormat("zh-CN");
const percentage = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });

let activeFilters;
let activeStats;

function showStatus(element, message, retry) {
    element.textContent = message;
    element.hidden = !message;
    if (retry) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "text-button";
        button.textContent = "重试";
        button.addEventListener("click", retry);
        element.append(" ", button);
    }
}

function clearPicker(config) {
    const placeholder = config.parent ? "全部" + config.label : "请选择学科";
    config.select.replaceChildren(new Option(placeholder, ""));
    config.select.disabled = true;
}

function renderChoices(config, items, preferred) {
    const { select, parent, label, nameKey } = config;
    if (!items.length) {
        select.replaceChildren(new Option("暂无" + label, ""));
        return;
    }
    const options = items.map((item) => new Option(item[nameKey], item.id));
    if (parent) {
        options.unshift(new Option("全部" + label, ""));
    }
    select.replaceChildren(...options);
    if (options.some((option) => option.value === preferred)) {
        select.value = preferred;
    }
    select.disabled = false;
}

async function loadPickers(start, preferred = []) {
    const request = Symbol();
    activeFilters = request;
    const targets = scopes.slice(start);
    targets.forEach(clearPicker);
    showStatus(filterStatus, "");

    for (const config of targets) {
        if (config.parent && !config.parent.value) {
            return;
        }
        config.select.replaceChildren(new Option("正在加载…", ""));
        try {
            const key = config.scope + "s";
            const filters = config.parent ? { [config.parentKey]: config.parent.value } : {};
            const items = await listChoices("/api/" + key, key, filters);
            if (activeFilters !== request) {
                return;
            }
            renderChoices(config, items, preferred[scopes.indexOf(config)]);
        } catch (error) {
            if (activeFilters === request) {
                clearPicker(config);
                const retryAt = scopes.indexOf(config);
                showStatus(filterStatus, error.message, () => loadPickers(retryAt, preferred).then(loadStats));
            }
            return;
        }
    }
}

function showDateWarning(element, label, days) {
    element.textContent = days > 0 ? label + " " + numbers.format(days) + " 天" : "";
    element.hidden = !(days > 0);
}

function renderSchedule(progress) {
    schedule.hidden = !progress;
    if (!progress) {
        return;
    }
    launch.textContent = progress.launch_date || "未设置";
    planned.textContent = progress.unscheduled ? "未排期" : progress.plan_completed_at || "—";
    actual.textContent = progress.in_progress ? "进行中" : progress.actual_completed_at || "—";
    showDateWarning(plannedWarning, "预计延误", progress.delay_days);
    showDateWarning(actualWarning, "已逾期", progress.overdue_days);
}

function renderStats(data, label) {
    title.textContent = label + " · " + data.name;
    total.textContent = numbers.format(data.total);
    rate.textContent = percentage.format(data.completion_rate);
    overdue.textContent = numbers.format(data.overdue_count);
    overdueMetric.classList.toggle("has-overdue", data.overdue_count > 0);
    for (const [state, count] of Object.entries(data.counts)) {
        counts.get(state).textContent = numbers.format(count);
        bars.get(state).style.width = (data.total ? count / data.total * 100 : 0) + "%";
    }
    empty.hidden = data.total !== 0;
    renderSchedule(data.schedule);
    result.hidden = false;
}

async function loadStats() {
    const request = Symbol();
    activeStats = request;
    result.hidden = true;
    const selected = scopes.findLast((config) => config.select.value);
    if (!selected) {
        showStatus(status, filterStatus.hidden ? "暂无可统计的学科。" : "");
        return;
    }

    showStatus(status, "正在加载统计…");
    const params = new URLSearchParams({ scope: selected.scope, id: selected.select.value });
    try {
        const data = await apiFetch("/api/stats?" + params);
        if (activeStats === request) {
            renderStats(data, selected.label);
            showStatus(status, "");
        }
    } catch (error) {
        if (activeStats === request) {
            showStatus(status, error.message, loadStats);
        }
    }
}

scopes.forEach((config, index) => {
    config.select.addEventListener("change", () => {
        loadPickers(index + 1);
        loadStats();
    });
});

export async function showStats() {
    const preferred = scopes.map((config) => config.select.value);
    activeStats = undefined;
    result.hidden = true;
    showStatus(status, "正在加载统计范围…");
    const filters = loadPickers(0, preferred);
    const request = activeFilters;
    await filters;
    if (activeFilters === request) {
        await loadStats();
    }
}
