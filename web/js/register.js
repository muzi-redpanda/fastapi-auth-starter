/**
 * 注册页逻辑（web/js/register.js）
 *
 * 注册成功后后端会直接返回 token，所以这里保存 token 再跳课表页；
 * 如果账号已存在（409），提示改用登录。
 */

import { registerUser } from "./api.js";
import { setToken, readValues, showMsg, errorMessage, setBusy } from "./auth.js";

const form = document.getElementById("registerForm");
const registerBtn = document.getElementById("registerBtn");

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  const { username, email, password, password2 } = readValues(
    "username", "email", "password", "password2"
  );

  if (!username || !email || !password) {
    showMsg("用户名、邮箱、密码都要填");
    return;
  }
  if (!/^[A-Za-z0-9_]{3,32}$/.test(username)) {
    showMsg("用户名只能用字母、数字、下划线，长度 3-32");
    return;
  }
  if (password.length < 8) {
    showMsg("密码至少 8 位");
    return;
  }
  if (password !== password2) {
    showMsg("两次输入的密码不一样");
    return;
  }

  showMsg("");
  setBusy(registerBtn, true, "注册中…");
  try {
    const auth = await registerUser({ username, email, password });
    setToken(auth.access_token);
    showMsg("注册成功，正在进入首页…", "ok");
    setTimeout(() => { location.href = "index.html"; }, 400);
  } catch (error) {
    let text = errorMessage(error);
    if (error.status === 409) {
      text += "；这个账号已经注册过了，直接回登录页登录即可";
    }
    showMsg(text);
    setBusy(registerBtn, false);
  }
});
