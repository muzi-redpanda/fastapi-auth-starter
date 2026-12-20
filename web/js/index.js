/**
 * 首页逻辑（web/js/index.js）
 *
 * 首页不做强制登录：没登录也能浏览，只是显示「未登录」。
 * 已登录时显示用户名，并按本地保存的课表汇总今日课程。
 */

import { requireUser, logout } from "./auth.js";
import { localAsTables, headerEndOf, dayColumnsOf, DAYS } from "./local-schedule.js";

const usernameEl = document.getElementById("username");
const loginLink = document.getElementById("loginLink");
const logoutBtn = document.getElementById("logoutBtn");
const summary = document.getElementById("summary");
const todayEl = document.getElementById("today");

function showToday() {
  const week = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const now = new Date();
  todayEl.textContent = "今天是 " + now.getFullYear() + " 年 " + (now.getMonth() + 1)
    + " 月 " + now.getDate() + " 日 " + week[now.getDay()];
}

/** 从本地课表取出今天的课程名。 */
function todayCourses() {
  const tables = localAsTables();
  const grid = tables[0].grid;
  const headRows = headerEndOf(grid) + 1;
  const dayCols = dayColumnsOf(grid, headRows);
  const now = DAYS[new Date().getDay()] || "周日";
  const today = [];
  grid.slice(headRows).forEach((row) => {
    Object.keys(dayCols).forEach((colStr) => {
      const col = Number(colStr);
      if (dayCols[col] !== now) return;
      const text = String(row[col] || "").trim();
      if (text && !/^[-—–\s]+$/.test(text)) today.push(text.split("\n")[0]);
    });
  });
  return today;
}

logoutBtn.addEventListener("click", logout);

(async function boot() {
  showToday();
  summary.innerHTML = "<li>登录后显示本地保存的课程</li>";

  const user = await requireUser(false).catch(() => null);
  if (!user) return;

  usernameEl.textContent = user.username;
  loginLink.hidden = true;
  logoutBtn.hidden = false;

  const today = todayCourses();
  summary.innerHTML = today.length
    ? today.map((c) => `<li>${c}</li>`).join("")
    : "<li>今天没有课，好好休息</li>";
})();
