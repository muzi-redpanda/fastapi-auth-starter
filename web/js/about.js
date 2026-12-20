/** 关于页（web/js/about.js）：只做登录态展示，不强制登录。 */

import { requireUser, logout } from "./auth.js";

document.getElementById("logoutBtn").addEventListener("click", logout);

(async function boot() {
  const user = await requireUser(false).catch(() => null);
  if (!user) return;
  document.getElementById("username").textContent = user.username;
  document.getElementById("loginLink").hidden = true;
  document.getElementById("logoutBtn").hidden = false;
})();
