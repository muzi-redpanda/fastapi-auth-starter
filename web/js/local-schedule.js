/**
 * 本地课表数据（web/js/local-schedule.js）
 *
 * 第 15 周（2026-12-14 ~ 12-20）手工录入的课表，课表页与课程详情页共用它渲染。
 */

/** 节次时间，按大节对齐 */
export const SLOTS = [
  { id: "0102", time: "8:00-9:30" },
  { id: "0304", time: "9:50-11:20" },
  { id: "0607", time: "14:00-15:30" },
  { id: "0809", time: "15:50-17:20" },
  { id: "1112", time: "18:30-20:00" },
];

export const DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

/** 课程名 -> 附加信息，用于课程详情页 */
export const COURSE_INFO = [
  { name: "大学英语1", type: "必修", teacher: "刘清瑞", room: "C202/206" },
  { name: "形势与政策", type: "必修", teacher: "张雅茹", room: "B302/306" },
  { name: "军事理论", type: "必修", teacher: "刘敬豪", room: "B303/305" },
  { name: "中国近现代史纲要", type: "必修", teacher: "张鸿宇", room: "C302/306" },
  { name: "中华民族共同体概论", type: "必修", teacher: "张蕊", room: "C405/407" },
  { name: "公共体育1", type: "必修", teacher: "林宇", room: "日照校区田径场" },
  { name: "Python程序设计", type: "必修", teacher: "王猛", room: "C102/106" },
  { name: "TED观察：医疗人文与AI", type: "选修", teacher: "王磊", room: "不用场地" },
  { name: "善终、善别与善生", type: "选修", teacher: "柳秋实", room: "C202/206" },
];

/** 本地课表：[节次下标][星期下标] = { name, room } 或 null（第 15 周 2026-12-14 ~ 12-20） */
export const LOCAL_GRID = [
  // 0102
  [
    null,
    { name: "中国近现代史纲要", room: "C302/306" },
    null,
    { name: "中国近现代史纲要", room: "C302/306" },
    null,
    { name: "TED观察：医疗人文与AI", room: "不用场地" },
    null,
  ],
  // 0304
  [
    { name: "大学英语1", room: "C202/206" },
    { name: "中华民族共同体概论", room: "C405/407" },
    { name: "军事理论", room: "B303/305" },
    { name: "中华民族共同体概论", room: "C405/407" },
    { name: "军事理论", room: "B303/305" },
    { name: "善终、善别与善生", room: "C202/206" },
    null,
  ],
  // 0607
  [
    null,
    { name: "公共体育1", room: "日照校区田径场" },
    { name: "Python程序设计", room: "0642/0646-6C机房" },
    null,
    null,
    { name: "TED观察：医疗人文与AI", room: "不用场地" },
    null,
  ],
  // 0809
  [
    { name: "形势与政策", room: "B302/306" },
    { name: "Python程序设计", room: "C102/106" },
    null,
    null,
    null,
    { name: "善终、善别与善生", room: "C202/206" },
    null,
  ],
  // 1112
  [
    { name: "军事理论", room: "B303/305" },
    null,
    null,
    null,
    null,
    null,
    null,
  ],
];

/** 把本地课表转成和后端一致的结构，方便用同一个渲染函数画出来。 */
export function localAsTables() {
  const header = ["节次", ...DAYS];
  const grid = LOCAL_GRID.map((row, index) => [
    SLOTS[index].id + " " + SLOTS[index].time,
    ...row.map((cell) => (cell ? cell.name + "\n" + cell.room : "")),
  ]);
  return [{ id: "local", className: "local", grid: [header, ...grid] }];
}

/** 统计每天每节的空位，用于「空闲时段」。 */
export function freeSlots() {
  const out = [];
  DAYS.forEach((day, dayIndex) => {
    const empty = SLOTS
      .filter((_, slotIndex) => !LOCAL_GRID[slotIndex][dayIndex])
      .map((slot) => slot.id);
    if (empty.length) out.push({ day, slots: empty });
  });
  return out;
}

/** 找到表头最后一行的下标：常见「节次/星期」+「周一…」两行表头。 */
export function headerEndOf(grid) {
  let end = 0;
  const limit = Math.min(3, grid.length);
  for (let i = 0; i < limit; i++) {
    const row = (grid[i] || []).map((c) => String(c));
    if (row.some((c) => c.includes("周一")) || row.some((c) => c === "星期" || c === "节次")) end = i;
  }
  return end;
}

/** 从若干张表里挑出真正的周课表（表头含「周一」或「星期X」）。 */
export function findWeeklyTable(tables) {
  return (tables || []).find((t) =>
    (t.grid || []).slice(0, 3).some((row) =>
      (row || []).some((c) => /周[一二三四五六日天]/.test(String(c)))
    )
  ) || null;
}

const DAY_CN = {
  星期一: 0, 星期二: 1, 星期三: 2, 星期四: 3, 星期五: 4,
  星期六: 5, 星期日: 6, 星期天: 6,
};

/** 把单元格里的课程条目清洗成 { name, room }；空单元格返回 null。 */
export function parseCourseCell(text) {
  const lines = String(text ?? "").split("\n").map((s) => s.trim()).filter(Boolean);
  if (!lines.length) return null;
  const blank = lines.every((l) => /^[-—–\s]+$/.test(l) || l === "无" || l === "空");
  if (blank) return null;

  // 一条课程里可能塞了多段：课程名、教师、教室。先把教师行去掉。
  const kept = [];
  lines.forEach((line) => {
    if (/教师|任课|老师/.test(line)) return;
    kept.push(line);
  });

  let name = kept[0] || "";
  let room = "";
  // 教室常以「教室: / 地点: / 场地:」或 C302/306、0642-6C机房 这类形式出现
  const roomLine = kept.find((l) => /教室[:：]|地点[:：]|场地[:：]|机房|田径场|不用场地/.test(l));
  if (roomLine) {
    room = roomLine.replace(/.*?[:：]\s*/, "").trim();
    if (kept.indexOf(roomLine) === 0) name = kept[1] || "";
  } else if (kept.length >= 2) {
    room = kept.slice(1).join(" ");
  }
  name = name.replace(/\s+/g, " ").trim();
  if (!name) return null;
  return { name, room };
}

/**
 * 识别「星期做行、时间段做列」的月历式表格，转置成 节次×星期 的周课表网格。
 * 返回 { grid, count }；识别不出返回 null。
 */
export function buildWeeklyFromCalendar(tables) {
  const WEEK = DAYS;
  for (const table of tables || []) {
    const grid = table.grid || table;
    if (!Array.isArray(grid) || grid.length < 3) continue;

    // 找时间表头行：含 2 个以上形如 8:00 的单元格
    const timeRowIdx = grid.findIndex((row) =>
      row.filter((c) => /^\d{1,2}[:：]\d{2}/.test(String(c).trim())).length >= 2
    );
    if (timeRowIdx < 0) continue;

    const timeCols = grid[timeRowIdx]
      .map((c, i) => ({ c: String(c).trim(), i }))
      .filter((x) => /^\d{1,2}[:：]\d{2}/.test(x.c) && x.i > 0);
    if (timeCols.length < 2) continue;

    const dayRows = [];
    grid.slice(timeRowIdx + 1).forEach((row) => {
      const label = String(row[0] || "").trim();
      if (DAY_CN[label] !== undefined) dayRows.push({ dayIndex: DAY_CN[label], row });
    });
    if (dayRows.length < 5) continue;

    const outGrid = [["节次", ...WEEK]];
    timeCols.forEach(({ c, i }) => {
      const out = [c];
      WEEK.forEach((_, dayIndex) => {
        const hit = dayRows.find((d) => d.dayIndex === dayIndex);
        const cell = hit ? parseCourseCell(hit.row[i]) : null;
        out.push(cell ? [cell.name, cell.room].filter(Boolean).join("\n") : "");
      });
      outGrid.push(out);
    });

    const count = outGrid.slice(1)
      .reduce((n, r) => n + r.slice(1).filter((x) => x).length, 0);
    if (count < 3) continue;
    return { grid: outGrid, count };
  }
  return null;
}

/**
 * 识别「一行一节课」的列表式表格（课程 / 星期 / 起始时间 / 教室），
 * 重排成 节次×星期 的周课表网格。返回 { grid, count }；识别不出返回 null。
 */
export function buildWeeklyFromList(tables) {
  const WEEK = DAYS;
  const CN_TO_INDEX = { 周一: 0, 周二: 1, 周三: 2, 周四: 3, 周五: 4, 周六: 5, 周日: 6 };
  for (const table of tables || []) {
    const grid = table.grid || table;
    if (!Array.isArray(grid) || grid.length < 2) continue;

    const headRow = grid.findIndex((row) =>
      row.some((c) => /课程|名称/.test(String(c))) &&
      row.some((c) => /星期|周次|时间/.test(String(c)))
    );
    if (headRow < 0) continue;

    const head = grid[headRow];
    const col = (word) => head.findIndex((c) => String(c).includes(word));
    const cName = col("课程") >= 0 ? col("课程") : col("名称");
    const cWeek = col("星期") >= 0 ? col("星期") : col("周");
    const cStart = col("起始时间") >= 0 ? col("起始时间") : col("时间");
    const cRoom = head.findIndex((c) => /教室|地点|场地|机房/.test(String(c)));
    if (cName < 0 || cWeek < 0 || cStart < 0) continue;

    const entries = [];
    grid.slice(headRow + 1).forEach((row) => {
      const dayLabel = String(row[cWeek] || "").trim();
      let dayIndex = CN_TO_INDEX[dayLabel];
      if (dayIndex === undefined) dayIndex = DAY_CN[dayLabel];
      const name = String(row[cName] || "").trim();
      if (dayIndex === undefined || !name) return;
      entries.push({
        dayIndex,
        start: String(row[cStart] || "").trim(),
        name,
        room: cRoom >= 0 ? String(row[cRoom] || "").trim() : "",
      });
    });
    if (entries.length < 3) continue;

    const slotKeys = [...new Set(entries.map((e) => e.start))].sort();
    const outGrid = [["节次", ...WEEK]];
    slotKeys.forEach((slot) => {
      const row = [slot];
      WEEK.forEach((_, dayIndex) => {
        const cells = entries.filter((e) => e.start === slot && e.dayIndex === dayIndex);
        row.push(cells.length
          ? cells.map((e) => [e.name, e.room].filter(Boolean).join("\n")).join("\n\n")
          : "");
      });
      outGrid.push(row);
    });
    return { grid: outGrid, count: entries.length };
  }
  return null;
}

/** 按表头文字算出 { 列下标: 星期 }。 */
export function dayColumnsOf(grid, headRows) {
  const map = {};
  grid.slice(0, headRows).forEach((row) => {
    (row || []).forEach((cell, col) => {
      const text = String(cell).trim();
      if (DAYS.includes(text) && map[col] === undefined) map[col] = text;
    });
  });
  return map;
}

/** 课程名归类：去掉末尾的「1」「(上)」之类差异，便于合并同一门课。 */
export function normalizeCourseName(name) {
  return String(name || "").replace(/[\s\d()（）上中下]+$/g, "").trim();
}
export function todaySummary(grid) {
  const dayIndex = (new Date().getDay() + 6) % 7; // 周一=0
  let morning = 0;
  let afternoon = 0;
  const list = [];
  (grid || LOCAL_GRID).forEach((row, index) => {
    const cell = row[dayIndex];
    if (!cell) return;
    if (index < 2) morning += 1; else afternoon += 1;
    list.push({ slot: SLOTS[index], name: cell.name || cell, room: cell.room || "" });
  });
  return { morning, afternoon, list, dayIndex };
}
