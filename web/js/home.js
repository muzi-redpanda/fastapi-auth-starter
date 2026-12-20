const API_BASE = "http://127.0.0.1:8000";

window.addEventListener("DOMContentLoaded", async function () {
    const nameEl = document.getElementById("username");
    const token = localStorage.getItem("token");

    if (!token) {
        location.href = "login.html";
        return;
    }

    try {
        const res = await fetch(API_BASE + "/api/auth/me", {
            headers: { "Authorization": "Bearer " + token }
        });

        if (res.status === 401) {
            alert("登录已过期，请重新登录");
            localStorage.clear();
            location.href = "login.html";
            return;
        }

        if (!res.ok) {
            nameEl.textContent = "获取失败（" + res.status + "）";
            return;
        }

        const data = await res.json();
        nameEl.textContent = data.username || "未知用户";

    } catch (err) {
        nameEl.textContent = "网络错误：" + err.message;
    }
});

document.getElementById("logoutBtn").addEventListener("click", function () {
    localStorage.clear();
    location.href = "login.html";
});