import { apiFetch, showToast } from "./api.js";

const form = document.querySelector("#settings-form");
const status = document.querySelector("#settings-status");
const retry = document.querySelector("#settings-retry");
const cosPanel = document.querySelector("#settings-cos");
const cosStatus = document.querySelector("#settings-cos-status");
const inputs = [...(form?.querySelectorAll("input[name]") ?? [])];
const save = form?.querySelector('button[type="submit"]');
const errorMessage = form?.querySelector(".form-error");
const holidayForm = document.querySelector("#settings-holidays");
const holidayDates = document.querySelector("#settings-holiday-dates");
const holidaySave = holidayForm?.querySelector('button[type="submit"]');
const holidayError = holidayForm?.querySelector(".form-error");

let initialSettings;
let activeRequest;
let pendingSave;

function renderSettings({ settings, cos }) {
    initialSettings = settings;
    for (const input of inputs) {
        input.value = settings[input.name];
    }
    save.disabled = true;
    cosStatus.textContent = cos.configured ? "参数检查通过" : "需要补充或修正 COS 参数";
    cosStatus.toggleAttribute("data-incomplete", !cos.configured);
    const visibleValues = { COS_REGION: cos.region, COS_BUCKET: cos.bucket };
    for (const parameter of cosPanel.querySelectorAll("[data-cos-parameter]")) {
        const key = parameter.dataset.cosParameter;
        if (cos.missing.includes(key)) {
            parameter.textContent = "未配置";
        } else if (cos.invalid.includes(key)) {
            parameter.textContent = "格式无效";
        } else {
            parameter.textContent = visibleValues[key] || "已配置";
        }
    }
    form.hidden = false;
    holidayForm.hidden = false;
    cosPanel.hidden = false;
}

function changedSettings() {
    return Object.fromEntries(inputs.map((input) => [
        input.name, input.type === "number" ? input.valueAsNumber : input.value,
    ]).filter(([key, value]) => value !== initialSettings[key]));
}

export async function showSettings() {
    const request = Symbol();
    activeRequest = request;
    status.textContent = "正在加载设置…";
    status.hidden = false;
    retry.hidden = true;
    form.hidden = true;
    holidayForm.hidden = true;
    cosPanel.hidden = true;
    errorMessage.hidden = true;
    await pendingSave;
    try {
        const result = await apiFetch("/api/settings");
        if (activeRequest === request) {
            renderSettings(result);
            status.hidden = true;
        }
    } catch (error) {
        if (activeRequest === request) {
            status.textContent = error.message;
            retry.hidden = false;
        }
    }
}

retry?.addEventListener("click", showSettings);
form?.addEventListener("input", () => {
    save.disabled = !form.checkValidity() || !Object.keys(changedSettings()).length;
});

holidayForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (holidaySave.disabled) {
        return;
    }
    holidayError.hidden = true;
    const lines = holidayDates.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const dates = lines.map((line) => line.split(/\s*至\s*/));
    if (dates.some((parts) => parts.length > 2)) {
        holidayError.textContent = "每行填写一个日期，或用「至」连接开始和结束日期。";
        holidayError.hidden = false;
        return;
    }
    const ranges = dates.map(([from, to = from]) => ({ from, to }));
    holidaySave.disabled = true;
    holidayDates.disabled = true;
    try {
        const result = await apiFetch("/api/calendar/holidays", { method: "PUT", body: { ranges } });
        holidayForm.reset();
        showToast("已设置 " + result.count + " 天节日。");
    } catch (error) {
        holidayError.textContent = error.message;
        holidayError.hidden = false;
    } finally {
        holidaySave.disabled = false;
        holidayDates.disabled = false;
    }
});
form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = changedSettings();
    if (pendingSave || !Object.keys(body).length) {
        return;
    }
    const request = activeRequest;
    errorMessage.hidden = true;
    save.disabled = true;
    inputs.forEach((input) => { input.disabled = true; });
    pendingSave = apiFetch("/api/settings", { method: "PATCH", body });
    try {
        const result = await pendingSave;
        if (request === activeRequest) {
            renderSettings(result);
        }
        showToast("系统设置已保存。");
    } catch (error) {
        if (request === activeRequest) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
            save.disabled = false;
        }
    } finally {
        inputs.forEach((input) => { input.disabled = false; });
        pendingSave = undefined;
    }
});
