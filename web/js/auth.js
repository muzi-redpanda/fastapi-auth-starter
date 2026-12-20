/**
 * 登录态工具（web/js/auth.js）
 *
 * 令牌存在 sessionStorage 里，只在当前浏览器标签页有效：
 * 关闭标签页 / 重新双击 start.bat 打开新页面时登录态自动失效，
 * 必须重新登录注册，满足"每次进入之前都要登录"的要求。
 * 是否真的登录，一律以后端 /api/auth/me 的结果为准。
 */

import { getCurrentUser } from "./api.js";

export const TOKEN_KEY = "***";
const LEGACY_KEYS = ["token", "username"];

export function getToken() {
  return sessionStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
}

/** 清掉令牌：当前标签页的，以及早期版本遗留在 localStorage 的。 */
export function clearToken() {
  sessionStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(TOKEN_KEY);
  LEGACY_KEYS.forEach((key) => {
    sessionStorage.removeItem(key);
    localStorage.removeItem(key);
  });
}

/** 退出登录：清 Token 后回登录页。 */
export function logout() {
  clearToken();
  location.href = "login.html";
}

/**
 * 取当前用户；未登录 / Token 失效时自动跳回登录页并返回 null。
 * @param {boolean} redirect 是否自动跳转，默认 true
 */
export async function requireUser(redirect = true) {
  const token = getToken();
  if (!token) {
    if (redirect) location.href = "login.html";
    return null;
  }
  try {
    return await getCurrentUser(token);
  } catch (error) {
    if (error.status === 401) {
      clearToken();
      if (redirect) location.href = "login.html";
      return null;
    }
    throw error;
  }
}

/** 表单里读取输入值。 */
export function readValues(...ids) {
  const out = {};
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (el) out[id] = el.value.trim();
  });
  return out;
}

/** 把后端 detail（字符串或校验错误数组）转成一行提示。 */
export function errorMessage(error) {
  if (!error) return "请求失败";
  if (error.status === 0) return error.message || "连不上后端，请确认 start.bat 已经启动";
  if (error.status === 429) return error.message || "操作太频繁，稍等一分钟再试";
  return error.message || "请求失败";
}

/** 显示提示，type 传 "ok" 时显示为绿色。 */
export function showMsg(text, type = "") {
  const box = document.getElementById("msg");
  if (!box) return;
  box.textContent = text || "";
  box.className = "msg" + (type ? " " + type : "");
}

/** 切换按钮可用状态并改文案。 */
export function setBusy(button, busy, busyText) {
  if (!button) return;
  if (busy) {
    button.dataset.text = button.textContent;
    button.textContent = busyText || "处理中…";
    button.disabled = true;
  } else {
    if (button.dataset.text) button.textContent = button.dataset.text;
    button.disabled = false;
  }
}
