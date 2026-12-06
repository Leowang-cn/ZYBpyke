const csrfToken = document.querySelector('meta[name="csrf-token"]').content;

export async function apiFetch(path, { method = "GET", body, redirectOnUnauthorized = true } = {}) {
    const headers = { Accept: "application/json" };
    if (method !== "GET" && method !== "HEAD") {
        headers["X-CSRF-Token"] = csrfToken;
    }
    if (body !== undefined) {
        headers["Content-Type"] = "application/json";
    }

    let response;
    try {
        response = await fetch(path, {
            method,
            headers,
            body: body === undefined ? undefined : JSON.stringify(body),
        });
    } catch {
        throw new Error("无法连接服务器，请重试。");
    }

    if (response.status === 401 && redirectOnUnauthorized) {
        window.location.replace("/login");
    }

    const data = await response.json().catch(() => null);
    if (!response.ok) {
        const error = new Error(data?.error || "请求失败，请重试。");
        error.status = response.status;
        error.data = data;
        throw error;
    }
    return data;
}

export function showToast(message) {
    const toast = document.querySelector("#toast");
    toast.hidden = false;
    toast.textContent = message;
}

export async function listChoices(path, key, filters = {}) {
    const items = [];
    let page = 1;
    let hasMore;
    do {
        const params = new URLSearchParams({ ...filters, page });
        const result = await apiFetch(path + "?" + params);
        items.push(...result[key]);
        hasMore = result.has_more;
        page += 1;
    } while (hasMore);
    return items;
}
