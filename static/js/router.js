import { apiFetch, showToast } from "./api.js";
import { showBoard } from "./board.js";
import { showCalendar } from "./calendar.js";
import { showCourses } from "./courses.js";
import { showGantt } from "./gantt.js";
import { showMemberDirectory } from "./members.js";
import { showSegmentTypes } from "./segment-types.js";
import { showSettings } from "./settings.js";
import { showStats } from "./stats.js";
import { showWorkflowDirectory } from "./workflows.js";

const title = document.querySelector("#page-title");
const status = document.querySelector("#page-status");
const backToCourses = document.querySelector("#back-to-courses");
const placeholder = document.querySelector("#module-placeholder");
const directory = document.querySelector("#member-directory");
const workflows = document.querySelector("#workflow-directory");
const segmentTypes = document.querySelector("#segment-types-directory");
const courses = document.querySelector("#course-directory");
const gantt = document.querySelector("#gantt-directory");
const calendar = document.querySelector("#calendar-directory");
const board = document.querySelector("#board-directory");
const stats = document.querySelector("#stats-directory");
const settings = document.querySelector("#settings-directory");
const navLinks = [...document.querySelectorAll("[data-route]")];
const routeNames = new Map(navLinks.map((link) => [link.dataset.route, link.textContent.trim()]));
const projectName = document.title;

function renderRoute() {
    const path = window.location.hash.slice(1);
    const courseMatch = /^\/courses\/(\d+)$/.exec(path);
    const detail = Boolean(courseMatch);
    const name = detail ? "课程详情" : routeNames.get(path);
    const showDirectory = path === "/members";
    const showWorkflows = path === "/workflows";
    const showCatalog = path === "/segment-types";
    const showCoursePage = path === "/courses" || detail;
    const showGanttPage = path === "/gantt";
    const showCalendarPage = path === "/calendar";
    const showBoardPage = path === "/board";
    const showStatsPage = path === "/stats";
    const showSettingsPage = path === "/settings" && Boolean(settings);

    title.textContent = name ?? "页面不存在";
    status.textContent = name ? "此模块将在后续阶段开放。" : "请使用导航选择模块。";
    backToCourses.hidden = !detail && Boolean(name);
    document.title = title.textContent + " · " + projectName;
    placeholder.hidden = showDirectory || showWorkflows || showCatalog || showCoursePage ||
        showGanttPage || showCalendarPage || showBoardPage || showStatsPage || showSettingsPage;
    directory.hidden = !showDirectory;
    workflows.hidden = !showWorkflows;
    segmentTypes.hidden = !showCatalog;
    courses.hidden = !showCoursePage;
    gantt.hidden = !showGanttPage;
    calendar.hidden = !showCalendarPage;
    board.hidden = !showBoardPage;
    stats.hidden = !showStatsPage;
    if (settings) {
        settings.hidden = !showSettingsPage;
    }
    if (showDirectory) {
        showMemberDirectory();
    }
    if (showWorkflows) {
        showWorkflowDirectory();
    }
    if (showCatalog) {
        showSegmentTypes();
    }
    if (showCoursePage) {
        showCourses(courseMatch?.[1] ?? null);
    }
    if (showGanttPage) {
        showGantt();
    }
    if (showCalendarPage) {
        showCalendar();
    }
    if (showBoardPage) {
        showBoard();
    }
    if (showStatsPage) {
        showStats();
    }
    if (showSettingsPage) {
        showSettings();
    }

    for (const link of navLinks) {
        if (link.dataset.route === (detail ? "/courses" : path)) {
            link.setAttribute("aria-current", detail ? "location" : "page");
        } else {
            link.removeAttribute("aria-current");
        }
    }
}

if (!window.location.hash) {
    window.history.replaceState(null, "", "#/courses");
}
renderRoute();
window.addEventListener("hashchange", () => {
    renderRoute();
    title.focus();
});

const logout = document.querySelector("#logout");
logout.addEventListener("click", async () => {
    logout.disabled = true;
    document.querySelector("#toast").hidden = true;
    try {
        await apiFetch("/api/logout", { method: "POST" });
        window.location.replace("/login");
    } catch (error) {
        showToast(error.message);
        logout.disabled = false;
    }
});
