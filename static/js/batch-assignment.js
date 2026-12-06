import { apiFetch, listChoices, showToast } from "./api.js";

function taskSkills(task) {
    const skills = new Map(task.participant_skill_ids.map((id, index) => [
        id, task.participant_skill_names[index],
    ]));
    if (task.primary_skill_id) {
        skills.set(task.primary_skill_id, task.primary_skill_name);
    }
    return skills;
}

function commonSkills(tasks) {
    const [first, ...others] = tasks;
    const remainingSkills = others.map(taskSkills);
    return [...taskSkills(first)].filter(([id]) => remainingSkills.every((skills) => skills.has(id)));
}

function personField(skillId, skillName, people) {
    const field = document.createElement("div");
    field.className = "field";
    const label = document.createElement("label");
    const select = document.createElement("select");
    select.id = "batch-assignment-skill-" + skillId;
    select.name = String(skillId);
    label.htmlFor = select.id;
    label.textContent = skillName;
    select.add(new Option("保留现有指派", ""));
    select.add(new Option("清除指派", "clear"));
    for (const person of people) {
        if (person.skill_ids.includes(skillId)) {
            select.add(new Option(person.name, person.id));
        }
    }
    field.append(label, select);
    return field;
}

export function bindBatchAssignment(onSaved) {
    const dialog = document.querySelector("#batch-assignment-dialog");
    if (!dialog) {
        return null;
    }
    const open = document.querySelector("#open-batch-assignment");
    const clear = document.querySelector("#clear-batch-assignment-selection");
    const selectionStatus = document.querySelector("#batch-assignment-selection-status");
    const form = dialog.querySelector("form");
    const target = form.querySelector("[data-assignment-target]");
    const status = form.querySelector("[data-assignment-status]");
    const fieldset = form.querySelector("[data-assignment-fields]");
    const fields = fieldset.querySelector(".edit-fields");
    const error = form.querySelector(".form-error");
    const save = form.querySelector('[type="submit"]');
    const cancel = form.querySelector("[data-cancel]");
    const selected = new Map();
    let context;

    function updateSelection() {
        const count = selected.size;
        const hasCommonSkills = count >= 2 && commonSkills([...selected.values()]).length > 0;
        clear.hidden = count === 0;
        open.disabled = !hasCommonSkills;
        if (count < 2) {
            selectionStatus.textContent = count ? "已选 1 个任务，再勾选至少一个。" : "勾选至少两个任务进行批量指派。";
        } else {
            selectionStatus.textContent = "已选 " + count + " 个任务" + (hasCommonSkills ? "。" : "，这些任务没有共同工种。");
        }
    }

    function reset() {
        context = undefined;
        if (dialog.open) {
            dialog.close();
        }
        selected.clear();
        for (const checkbox of document.querySelectorAll(".batch-assignment-checkbox:checked")) {
            checkbox.checked = false;
        }
        updateSelection();
    }

    function addTaskCell(row, task) {
        const cell = row.insertCell();
        if (task.is_temp) {
            return;
        }
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "batch-assignment-checkbox";
        checkbox.checked = selected.has(task.id);
        checkbox.setAttribute("aria-label", "选择 " + task.segment_title + " · " + task.name);
        checkbox.addEventListener("change", () => {
            if (checkbox.checked) {
                selected.set(task.id, task);
            } else {
                selected.delete(task.id);
            }
            updateSelection();
        });
        cell.append(checkbox);
    }

    async function loadPeople(batch) {
        status.hidden = false;
        status.textContent = "正在加载可指派人员…";
        try {
            const people = await listChoices("/api/resources", "resources", { kind: "person" });
            if (context !== batch || !dialog.open) {
                return;
            }
            const active = people.filter((person) => person.active);
            fields.replaceChildren(...batch.skills.map(([id, name]) => personField(id, name, active)));
            fieldset.hidden = false;
            status.hidden = true;
        } catch (failure) {
            if (context === batch && dialog.open) {
                const retry = document.createElement("button");
                retry.type = "button";
                retry.className = "text-button";
                retry.textContent = "重试";
                retry.addEventListener("click", () => loadPeople(batch));
                status.replaceChildren(failure.message + " ", retry);
            }
        }
    }

    open.addEventListener("click", () => {
        const tasks = [...selected.values()];
        const skills = commonSkills(tasks);
        context = { courseId: tasks[0].course_id, taskIds: tasks.map((task) => task.id), skills };
        target.textContent = "指派 " + tasks.length + " 个任务";
        fields.replaceChildren();
        fieldset.hidden = true;
        fieldset.disabled = false;
        error.hidden = true;
        save.disabled = true;
        cancel.disabled = false;
        dialog.showModal();
        loadPeople(context);
    });
    clear.addEventListener("click", reset);
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
        if (cancel.disabled) {
            event.preventDefault();
        }
    });
    form.addEventListener("change", () => {
        error.hidden = true;
        save.disabled = !Array.from(fields.querySelectorAll("select")).some((select) => select.value);
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (save.disabled) {
            return;
        }
        const batch = context;
        const assignees = [];
        for (const [skillId, personId] of new FormData(form)) {
            if (personId) {
                assignees.push({ skill_id: Number(skillId), resource_id: personId === "clear" ? null : Number(personId) });
            }
        }
        save.disabled = true;
        cancel.disabled = true;
        fieldset.disabled = true;
        error.hidden = true;
        try {
            await apiFetch("/api/tasks/batch/assign", {
                method: "POST",
                body: { task_ids: batch.taskIds, assignees },
            });
            if (context === batch) {
                reset();
            }
            showToast("已更新 " + batch.taskIds.length + " 个任务的人员指派。");
            onSaved(batch.courseId);
        } catch (failure) {
            if (context === batch) {
                error.textContent = failure.message;
                error.hidden = false;
                save.disabled = false;
            }
        } finally {
            if (context === batch) {
                cancel.disabled = false;
                fieldset.disabled = false;
            }
        }
    });

    return { addTaskCell, reset };
}
