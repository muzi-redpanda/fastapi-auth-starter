/**
 * 登录页逻辑（web/js/login.js）
 *
 * 不管之前是否登录过，打开登录页就停在登录页；
 * 只有在本页提交账号密码、后端确认成功后才跳转到首页。
 */

import { loginUser } from "./api.js";
import { clearToken, setToken, readValues, showMsg, errorMessage, setBusy } from "./auth.js";

const form = document.getElementById("loginForm");
const loginBtn = document.getElementById("loginBtn");

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  const { account, password } = readValues("account", "password");
  if (!account || !password) {
    showMsg("账号和密码都要填");
    document.getElementById("account").focus();
    return;
  }

  showMsg("");
  setBusy(loginBtn, true, "登录中…");
  try {
    const auth = await loginUser({ account, password });
    clearToken();                    // 先清掉可能残留的旧 token
    setToken(auth.access_token);
    location.href = "index.html";    // 登录成功后先进首页
  } catch (error) {
    showMsg(errorMessage(error));
    setBusy(loginBtn, false);
  }
});
