import { apiFetch, showToast } from "./api.js";

const directory = document.querySelector("#member-directory");
const currentMemberId = Number(directory.dataset.memberId);
const createButton = document.querySelector("#create-member");
const skillSettings = document.querySelector("#skill-settings");
const skillDialog = document.querySelector("#skill-dialog");
const memberDialog = document.querySelector("#member-dialog");
const resetDialog = document.querySelector("#reset-password-dialog");
const resourceDialog = document.querySelector("#resource-dialog");
const changeDialog = document.querySelector("#change-password-dialog");

const pages = {};
for (const section of directory.querySelectorAll("[data-list]")) {
    const name = section.dataset.list;
    const pagination = section.querySelector(".directory-pagination");
    const page = {
        number: 1,
        table: section.querySelector("table"),
        status: section.querySelector('[role="status"]'),
        pagination,
        summary: pagination.querySelector("[data-page-summary]"),
        previous: pagination.querySelector("[data-prev]"),
        next: pagination.querySelector("[data-next]"),
    };
    page.previous.addEventListener("click", () => loadPage(name, page.number - 1));
    page.next.addEventListener("click", () => loadPage(name, page.number + 1));
    pages[name] = page;
}

let skillsRequest;

function loadSkills() {
    if (!skillsRequest) {
        const request = apiFetch("/api/skills")
            .then(({ skills }) => skills)
            .catch((error) => {
                if (skillsRequest === request) {
                    skillsRequest = undefined;
                }
                throw error;
            });
        skillsRequest = request;
    }
    return skillsRequest;
}

function rowButton(label, description, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "text-button";
    button.textContent = label;
    button.setAttribute("aria-label", description);
    button.addEventListener("click", onClick);
    return button;
}

function renderRows(name, table, items, skills) {
    const skillNames = new Map(skills.map((skill) => [skill.id, skill.name]));
    table.tBodies[0].replaceChildren();

    for (const item of items) {
        const listedSkills = item.skill_ids.map((id) => skillNames.get(id)).filter(Boolean);
        const work = listedSkills.join("、") || "—";
        const active = item.active ? "启用" : "停用";
        const row = table.tBodies[0].insertRow();

        if (name === "members") {
            const role = item.role === "admin" ? "管理员" : "成员";
            const fields = [item.display_name, item.username, item.group_name || "—", role, work, active];
            for (const field of fields) {
                row.insertCell().textContent = field;
            }
            const actions = row.insertCell();
            actions.className = "directory-actions";
            actions.append(
                rowButton("编辑", "编辑成员 " + item.display_name, () => openMember(item, skills)),
                rowButton("重置密码", "重置密码 " + item.display_name, () => {
                    openDialog(resetDialog, item);
                }),
            );
        } else {
            const kind = item.kind === "person" ? "人员" : "录制棚";
            for (const field of [item.name, kind, work, item.daily_hours, active]) {
                row.insertCell().textContent = field;
            }
            if (resourceDialog) {
                const actions = row.insertCell();
                actions.className = "directory-actions";
                actions.append(rowButton("编辑", "编辑资源 " + item.name, () => {
                    const form = openDialog(resourceDialog, item);
                    form.elements.daily_hours.value = item.daily_hours;
                    form.elements.active.checked = item.active;
                    form.elements.daily_hours.focus();
                }));
            }
        }
    }
}

async function loadPage(name, number = pages[name].number) {
    const page = pages[name];
    const request = Symbol();
    page.request = request;
    page.status.hidden = false;
    page.status.textContent = "正在加载…";
    page.table.hidden = true;
    page.pagination.hidden = true;
    if (name === "members") {
        createButton.disabled = true;
    }
    try {
        const [result, skills] = await Promise.all([
            apiFetch("/api/" + name + "?page=" + number),
            loadSkills(),
        ]);
        if (page.request !== request) {
            return;
        }
        const items = result[name];
        if (items.length === 0 && result.page > 1) {
            await loadPage(name, result.page - 1);
            return;
        }
        page.number = result.page;
        renderRows(name, page.table, items, skills);
        page.table.hidden = items.length === 0;
        page.status.hidden = items.length !== 0;
        page.status.textContent = name === "members" ? "暂时没有成员。" : "暂时没有资源。";
        page.pagination.hidden = page.number <= 1 && !result.has_more;
        page.summary.textContent = "第 " + page.number + " 页";
        page.previous.disabled = page.number <= 1;
        page.next.disabled = !result.has_more;
        if (name === "members") {
            createButton.disabled = false;
        }
    } catch (error) {
        if (page.request !== request) {
            return;
        }
        page.status.textContent = error.message + " ";
        page.status.append(rowButton("重试", name === "members" ? "重新加载成员" : "重新加载资源", () => {
            loadPage(name, number);
        }));
    }
}

export function showMemberDirectory() {
    skillsRequest = undefined;
    refreshMemberLists();
}

function refreshMemberLists() {
    for (const name of Object.keys(pages)) {
        loadPage(name);
    }
    if (skillSettings?.open) {
        renderSkillSettings();
    }
}

let skillSettingsRequest;

async function renderSkillSettings() {
    const request = Symbol();
    skillSettingsRequest = request;
    const table = skillSettings.querySelector("table");
    const status = skillSettings.querySelector('[role="status"]');
    table.hidden = true;
    status.hidden = false;
    status.textContent = "正在加载工种…";

    try {
        const skills = await loadSkills();
        if (skillSettingsRequest !== request) {
            return;
        }
        const rows = table.tBodies[0];
        rows.replaceChildren();
        for (const skill of skills) {
            const row = rows.insertRow();
            row.insertCell().textContent = skill.name;
            const actions = row.insertCell();
            actions.className = "directory-actions";
            actions.append(rowButton("编辑", "编辑工种 " + skill.name, () => openSkill(skill)));
        }
        table.hidden = skills.length === 0;
        status.hidden = skills.length > 0;
        status.textContent = "暂无工种。";
    } catch (error) {
        if (skillSettingsRequest === request) {
            status.replaceChildren(error.message + " ", rowButton("重试", "重新加载工种", renderSkillSettings));
        }
    }
}

function openSkill(skill = null) {
    const form = openDialog(skillDialog, skill);
    form.querySelector("h2").textContent = skill ? "编辑工种" : "新增工种";
    form.elements.name.value = skill?.name ?? "";
}

function openDialog(dialog, target = null) {
    const form = dialog.querySelector("form");
    form.reset();
    form.querySelector(".form-error").hidden = true;
    const targetName = form.querySelector("[data-target-name]");
    if (targetName) {
        targetName.textContent = target.display_name || target.name || target.username;
    }
    form.dataset.targetId = target?.id ?? "";
    dialog.showModal();
    return form;
}

function bindDialog(dialog, submit, success) {
    const form = dialog.querySelector("form");
    const errorMessage = form.querySelector(".form-error");
    const submitButton = form.querySelector('[type="submit"]');
    const cancelButton = form.querySelector("[data-cancel]");
    cancelButton.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (submitButton.disabled) {
            event.preventDefault();
        }
    });
    dialog.addEventListener("close", () => form.reset());
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submitButton.disabled) {
            return;
        }
        submitButton.disabled = true;
        cancelButton.disabled = true;
        errorMessage.hidden = true;
        const targetId = Number(form.dataset.targetId);
        let result;
        try {
            result = await submit(new FormData(form), targetId);
        } catch (error) {
            errorMessage.textContent = error.message;
            errorMessage.hidden = false;
            return;
        } finally {
            submitButton.disabled = false;
            cancelButton.disabled = false;
        }
        dialog.close();
        success(result, targetId);
    });
}

function openMember(member, skills) {
    const form = openDialog(memberDialog, member);
    form.querySelector("h2").textContent = member ? "编辑成员" : "新增成员";
    form.elements.username.value = member?.username ?? "";
    form.elements.username.readOnly = Boolean(member);
    form.elements.display_name.value = member?.display_name ?? "";
    form.elements.group_name.value = member?.group_name ?? "";
    // The seeded administrator can retain its original unassigned group.
    form.elements.group_name.options[0].disabled = !member || Boolean(member.group_name);
    form.elements.role.value = member?.role ?? "member";
    form.elements.group_name.required = form.elements.role.value === "member" || form.elements.group_name.options[0].disabled;
    form.elements.active.checked = member?.active ?? true;
    form.elements.password.disabled = Boolean(member);
    form.querySelector("#initial-password-field").hidden = Boolean(member);

    const skillOptions = form.querySelector("#member-skills");
    skillOptions.replaceChildren();
    for (const skill of skills) {
        const box = document.createElement("input");
        box.type = "checkbox";
        box.name = "skill_ids";
        box.value = skill.id;
        box.checked = member?.skill_ids.includes(skill.id) ?? false;
        const label = document.createElement("label");
        label.className = "check-field";
        label.append(box, " " + skill.name);
        skillOptions.append(label);
    }
    const firstField = member ? form.elements.display_name : form.elements.username;
    firstField.focus();
}

if (createButton) {
    skillSettings.addEventListener("toggle", () => {
        if (skillSettings.open) {
            renderSkillSettings();
        }
    });
    document.querySelector("#create-skill").addEventListener("click", () => openSkill());
    bindDialog(skillDialog, (data, id) => apiFetch(id ? "/api/skills/" + id : "/api/skills", {
        method: id ? "PATCH" : "POST",
        body: { name: data.get("name") },
    }), (_, id) => {
        showToast(id ? "工种已更新。" : "工种已新增。");
        skillsRequest = undefined;
        refreshMemberLists();
    });

    createButton.addEventListener("click", async () => openMember(null, await loadSkills()));
    const memberForm = memberDialog.querySelector("form");
    memberForm.elements.role.addEventListener("change", () => {
        const group = memberForm.elements.group_name;
        group.required = memberForm.elements.role.value === "member" || group.options[0].disabled;
    });

    bindDialog(memberDialog, (data, id) => {
        const body = {
            display_name: data.get("display_name"),
            role: data.get("role"),
            active: data.has("active"),
            skill_ids: data.getAll("skill_ids").map(Number),
        };
        if (data.get("group_name")) {
            body.group_name = data.get("group_name");
        }
        if (id) {
            return apiFetch("/api/members/" + id, { method: "PATCH", body });
        }
        body.username = data.get("username");
        body.password = data.get("password");
        return apiFetch("/api/members", { method: "POST", body });
    }, (_, id) => {
        if (id === currentMemberId) {
            window.location.reload();
            return;
        }
        showToast(id ? "成员资料已更新。" : "成员已新增。");
        loadPage("members", id ? pages.members.number : 1);
        loadPage("resources");
    });

    bindDialog(resetDialog, (data, id) => apiFetch("/api/members/" + id + "/reset-password", {
        method: "POST",
        body: { password: data.get("password") },
    }), (_, id) => {
        if (id === currentMemberId) {
            window.location.replace("/login");
            return;
        }
        showToast("密码已重置。");
    });

    bindDialog(resourceDialog, (data, id) => apiFetch("/api/resources/" + id, {
        method: "PATCH",
        body: { daily_hours: Number(data.get("daily_hours")), active: data.has("active") },
    }), () => {
        showToast("资源已更新。");
        loadPage("resources");
    });
}

document.querySelector("#change-password").addEventListener("click", () => openDialog(changeDialog));
bindDialog(changeDialog, (data) => {
    const currentPassword = data.get("current_password");
    const newPassword = data.get("new_password");
    if (newPassword !== data.get("confirm_password")) {
        throw new Error("两次输入的新密码不一致。");
    }
    return apiFetch("/api/me/password", {
        method: "POST",
        body: { current_password: currentPassword, new_password: newPassword },
    });
}, () => showToast("密码已修改。"));
