/**
 * 课程详情页（web/js/course.js）
 *
 * 课程清单从本地录入的第 15 周课表汇总；支持按必修 / 选修筛选，点卡片展开详情。
 */

import { requireUser, logout } from "./auth.js";
import {
  COURSE_INFO, headerEndOf, findWeeklyTable, dayColumnsOf, normalizeCourseName,
  buildWeeklyFromList, buildWeeklyFromCalendar, localAsTables,
} from "./local-schedule.js";

const listEl = document.getElementById("courseList");
const countEl = document.getElementById("count");
const sourceEl = document.getElementById("source");
const usernameEl = document.getElementById("username");
const loginLink = document.getElementById("loginLink");
const logoutBtn = document.getElementById("logoutBtn");

let courses = [];
let filter = "全部";

/** 从本地课表网格里汇总课程 -> 上课时间列表。 */
function collectFromGrid(grid) {
  const headRows = headerEndOf(grid) + 1;
  const dayCols = dayColumnsOf(grid, headRows);
  const map = new Map();

  grid.slice(headRows).forEach((row) => {
    const slot = String(row[0] || "").replace(/\s+/g, " ").trim();
    if (!slot) return;
    Object.keys(dayCols).forEach((colStr) => {
      const blocks = String(row[Number(colStr)] || "").split(/\n{2,}/).map((b) => b.trim()).filter(Boolean);
      blocks.forEach((block) => {
        const parts = block.split("\n").map((s) => s.trim()).filter(Boolean);
        if (!parts.length || /^[-—–\s]+$/.test(parts[0])) return;
        const [name, room] = parts;
        const key = normalizeCourseName(name);
        if (!map.has(key)) map.set(key, { name, rooms: new Set(), times: [] });
        const item = map.get(key);
        if (room) item.rooms.add(room);
        item.times.push(dayCols[Number(colStr)] + " " + slot);
      });
    });
  });
  return [...map.values()];
}

function esc(value) {
  return String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function tagClass(type) {
  if (type === "选修") return "tag tag-elective";
  if (type === "实验") return "tag tag-lab";
  return "tag";
}

function paint() {
  const items = courses.filter((c) => filter === "全部" || c.type === filter);
  countEl.textContent = "共 " + courses.length + " 门课程，当前筛选「" + filter + "」显示 "
    + items.length + " 门";

  if (!items.length) {
    listEl.innerHTML = '<p class="empty">这个分类下暂时没有课程</p>';
    return;
  }

  listEl.innerHTML = items.map((c) =>
    '<div class="course" data-type="' + esc(c.type) + '">'
    + '<div class="course-head">'
    + '<span class="course-name">' + esc(c.name) + "</span>"
    + '<span class="' + tagClass(c.type) + '">' + esc(c.type) + "</span>"
    + '<span class="arrow">+</span>'
    + "</div>"
    + '<div class="course-body">'
    + (c.teacher ? "<p><b>任课教师：</b>" + esc(c.teacher) + "</p>" : "")
    + (c.rooms && c.rooms.size ? "<p><b>上课地点：</b>" + esc([...c.rooms].join("、")) + "</p>" : "")
    + (!c.rooms || !c.rooms.size ? "<p><b>上课地点：</b>" + esc(c.room || "未提供") + "</p>" : "")
    + (c.times && c.times.length ? '<p class="time-line"><b>上课时间：</b>' + esc(c.times.join("；")) + "</p>" : "")
    + "</div></div>"
  ).join("");

  listEl.querySelectorAll(".course-head").forEach((head) => {
    head.addEventListener("click", () => {
      const card = head.parentNode;
      card.classList.toggle("open");
      const arrow = head.querySelector(".arrow");
      if (arrow) arrow.textContent = card.classList.contains("open") ? "−" : "+";
    });
  });
}

document.getElementById("filterTabs").addEventListener("click", (event) => {
  const btn = event.target.closest(".tab-btn");
  if (!btn) return;
  filter = btn.dataset.type;
  document.querySelectorAll("#filterTabs .tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
  paint();
});

logoutBtn.addEventListener("click", logout);

/** 未登录：课程列表保持空白。 */
function showEmpty(text) {
  courses = [];
  countEl.textContent = text;
  listEl.innerHTML = '<p class="empty">课程列表目前是空的。</p>';
  sourceEl.textContent = "";
}

/** 从本地课表汇总课程与上课时间。 */
function collectFromTables(tables, sourceLabel) {
  const rebuilt = buildWeeklyFromList(tables) || buildWeeklyFromCalendar(tables);
  const weekly = rebuilt ? { grid: rebuilt.grid } : findWeeklyTable(tables);
  if (!weekly) return false;

  const known = new Map(COURSE_INFO.map((c) => [normalizeCourseName(c.name), c]));
  courses = collectFromGrid(weekly.grid).map((c) => {
    const info = known.get(normalizeCourseName(c.name)) || {};
    return {
      name: c.name,
      type: info.type || (/选修|观察|善终|讲座/.test(c.name) ? "选修" : "必修"),
      teacher: info.teacher || "未提供",
      rooms: c.rooms,
      times: c.times,
    };
  });
  sourceEl.textContent = sourceLabel;
  paint();
  return true;
}

(async function boot() {
  const user = await requireUser(false).catch(() => null);
  if (!user) {
    showEmpty("请先登录后再查看课表。");
    return;
  }
  usernameEl.textContent = user.username;
  loginLink.hidden = true;
  logoutBtn.hidden = false;
  const ok = collectFromTables(localAsTables(), "数据来源：本地保存的第 15 周课表");
  if (!ok) showEmpty("课表数据暂不可用。");
})();
