/**
 * 课表页逻辑（web/js/kebiao.js）
 *
 * 登录本站后，直接展示本地录入的第 15 周课表，按节次 × 星期渲染成标准网格。
 */

import { requireUser, logout, errorMessage } from "./auth.js";
import {
  DAYS, headerEndOf, findWeeklyTable, dayColumnsOf,
  buildWeeklyFromList, buildWeeklyFromCalendar, localAsTables,
} from "./local-schedule.js";

const els = {};
["username", "logoutBtn",
 "today", "stateBanner", "stateText", "weekTable", "weekSource", "todayList",
 "allTables", "freeList", "refreshBtn", "refreshAllBtn",
].forEach((id) => { els[id] = document.getElementById(id); });

/* ------------------------------ 通用小工具 ------------------------------ */

function showPanel(name) {
  document.querySelectorAll(".panel").forEach((p) => { p.hidden = p.id !== "panel-" + name; });
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.panel === name));
}

function banner(html, kind) {
  els.stateBanner.className = "banner " + (kind || "info");
  els.stateText.innerHTML = html;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function todayName() {
  return ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][new Date().getDay()];
}

/** 单元格文本转 HTML：双换行分课程块，块内换行把第二段起当作教室。 */
function cellHtml(text) {
  const blocks = String(text ?? "").split(/\n{2,}/).map((b) => b.trim()).filter(Boolean);
  if (!blocks.length) return '<span class="room">—</span>';
  return blocks.map((block) => {
    const parts = block.split("\n").map((s) => s.trim()).filter(Boolean);
    const head = escapeHtml(parts[0]);
    const rest = parts.slice(1).map((s) => `<span class="room">${escapeHtml(s)}</span>`);
    return [head, ...rest].join("<br>");
  }).join("<br><br>");
}

/** 渲染网格表格：表头行数与星期列按表头文字识别，今天那一列高亮。 */
function renderTable(grid, markToday) {
  if (!Array.isArray(grid) || !grid.length) return '<p class="empty">这张表没有内容</p>';
  const headRows = headerEndOf(grid) + 1;
  const dayCols = markToday ? dayColumnsOf(grid, headRows) : {};
  const now = todayName();

  const rows = grid.map((row, rowIndex) => {
    const cells = row.map((cell, colIndex) => {
      const isHead = rowIndex < headRows;
      const cls = [!isHead && colIndex === 0 ? "slot" : "",
                   dayCols[colIndex] === now ? "now" : ""].filter(Boolean).join(" ");
      const tag = isHead ? "th" : "td";
      const body = isHead ? escapeHtml(cell) : cellHtml(cell);
      return `<${tag}${cls ? ` class="${cls}"` : ""}>${body}</${tag}>`;
    }).join("");
    return "<tr>" + cells + "</tr>";
  }).join("");

  return "<table><tbody>" + rows + "</tbody></table>";
}

/* ------------------------------ 课表解析 ------------------------------ */

/** 按表头算出今天的课程与每天的空闲节次。 */
function analyse(grid) {
  const headRows = headerEndOf(grid) + 1;
  const dayCols = dayColumnsOf(grid, headRows);
  const now = todayName();
  const today = [];
  const free = [];

  grid.slice(headRows).forEach((row) => {
    const slot = String(row[0] || "").replace(/\s+/g, " ").trim();
    if (!slot) return;
    Object.keys(dayCols).forEach((colStr) => {
      const col = Number(colStr);
      const day = dayCols[col];
      const text = String(row[col] || "").trim();
      const isEmpty = !text || /^[-—–\s]+$/.test(text) || text === "无" || text === "空";
      if (day === now && !isEmpty) today.push({ slot, text });
      if (isEmpty) {
        const hit = free.find((f) => f.day === day);
        if (hit) { if (!hit.slots.includes(slot)) hit.slots.push(slot); }
        else free.push({ day, slots: [slot] });
      }
    });
  });

  free.sort((a, b) => DAYS.indexOf(a.day) - DAYS.indexOf(b.day));
  return { today, free };
}

function renderTodayList(items) {
  if (!items.length) {
    els.todayList.innerHTML = "<li><span class=\"t\">今天</span>没有课，好好休息</li>";
    return;
  }
  els.todayList.innerHTML = items.map((it) => {
    const parts = String(it.text || "").split("\n").filter(Boolean);
    return `<li><span class="t">${escapeHtml(it.slot)}</span><span>${escapeHtml(parts[0] || "")}</span>`
      + `<span class="r">${escapeHtml(parts.slice(1).join(" "))}</span></li>`;
  }).join("");
}

function renderFree(items) {
  els.freeList.innerHTML = items.length
    ? items.map((f) => `<li>${escapeHtml(f.day)}：${escapeHtml(f.slots.join("、"))}</li>`).join("")
    : "<li>每天都排满了</li>";
}

/* ------------------------------ 空白与渲染 ------------------------------ */

/** 登录 / 加载失败时：所有区域保持空白，只留引导。 */
function showEmptyGuide(html, kind) {
  els.weekTable.innerHTML = '<p class="empty">课表暂时无法加载。<br>'
    + "请确认本站服务已启动，然后刷新页面重试。</p>";
  els.allTables.innerHTML = '<p class="empty">暂时没有可显示的课程表。</p>';
  els.todayList.innerHTML = "<li><span class=\"t\">提示</span>加载成功后显示今日课程</li>";
  els.freeList.innerHTML = "<li>加载成功后显示空闲时段</li>";
  els.weekSource.textContent = "";
  banner(html, kind || "warn");
}

/**
 * 把课表表格归一成标准周课表网格（节次×星期）。
 * 本身已是标准网格的直接采用。
 * 返回 { weekly, count } 或 { weekly: null }。
 */
function normalizeWeekly(tables) {
  const rebuilt = buildWeeklyFromList(tables) || buildWeeklyFromCalendar(tables);
  if (rebuilt) return { weekly: { grid: rebuilt.grid }, count: rebuilt.count };
  const weekly = findWeeklyTable(tables);
  if (weekly) return { weekly, count: null };
  return { weekly: null };
}

/** 渲染本地课表。 */
function renderAll(tables, sourceLabel) {
  const { weekly, count } = normalizeWeekly(tables);

  els.weekTable.innerHTML = weekly
    ? renderTable(weekly.grid, true)
    : '<p class="empty">没有识别出可显示的周课表。</p>';

  // 「所有课表」标签也展示同一张标准周课表。
  els.allTables.innerHTML = weekly
    ? renderTable(weekly.grid, false)
    : '<p class="empty">没有可显示的课程表。</p>';

  if (weekly) {
    const info = analyse(weekly.grid);
    renderTodayList(info.today);
    renderFree(info.free);
  }
  const extra = count ? `（共 ${count} 节课）` : "";
  els.weekSource.textContent = sourceLabel ? `${sourceLabel}${extra}` : extra;
}

/** 渲染本地录入的第 15 周课表。 */
function loadSchedule() {
  renderAll(localAsTables(), "数据来源：本地保存的第 15 周课表");
  banner("当前显示本地保存的第 15 周课表（手工录入）。", "info");
  showPanel("week");
}

/* ------------------------------ 启动 ------------------------------ */

function showToday() {
  const now = new Date();
  els.today.textContent = `今天是 ${now.getFullYear()} 年 ${now.getMonth() + 1} 月 `
    + `${now.getDate()} 日 ${todayName()}`;
}

async function boot() {
  showToday();

  let user;
  try {
    user = await requireUser(true);
  } catch (error) {
    showEmptyGuide("连不上后端，请确认已经用 <b>start.bat</b> 启动服务。"
      + escapeHtml(errorMessage(error)), "err");
    return;
  }
  if (!user) return;                       // requireUser 已跳转登录页
  els.username.textContent = user.username;

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => showPanel(btn.dataset.panel));
  });

  els.logoutBtn.addEventListener("click", logout);
  els.refreshBtn.addEventListener("click", loadSchedule);
  els.refreshAllBtn.addEventListener("click", loadSchedule);

  loadSchedule();
}

boot();
