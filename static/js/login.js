import { apiFetch } from "./api.js";

const form = document.querySelector("#login-form");
const button = form.querySelector('button[type="submit"]');
const errorMessage = document.querySelector("#login-error");

form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button.disabled) {
        return;
    }

    button.disabled = true;
    button.textContent = "登录中…";
    errorMessage.hidden = true;
    const { username, password } = Object.fromEntries(new FormData(form));

    try {
        await apiFetch("/api/login", {
            method: "POST",
            body: { username, password },
            redirectOnUnauthorized: false,
        });
        window.location.replace("/#/courses");
    } catch (error) {
        errorMessage.hidden = false;
        errorMessage.textContent = error.message;
        button.textContent = "登录";
        button.disabled = false;
    }
});
