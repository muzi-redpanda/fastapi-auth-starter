"""教务系统对接模块（http://210.44.16.13/）。

济宁医学院教务管理系统（乘方"全新教务"）的登录与课表抓取由后端完成，原因有三：

1. 登录要图片验证码，必须人眼识别；
2. 密码按教务登录页的规则做 AES/ECB/PKCS7 加密，密钥 = 验证码重复 4 次
   （见其登录页脚本 CryptoJS.AES.encrypt(...)）；
3. 登录状态靠 JSESSIONID Cookie，浏览器直接跨域取不到，也存不下。

所以登录教务的请求都经本机后端转发：教务的 Cookie 只存在后端内存里，
按本地用户 id 隔离，不落库、也不下发给浏览器。

只依赖 Python 标准库，不引入任何第三方包。
"""

from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .config import settings

# --------------------------------------------------------------------------
# AES/ECB/PKCS7 —— 仅用于复现教务登录页 CryptoJS 的加密规则
# --------------------------------------------------------------------------


def _gf_mul(a: int, b: int) -> int:
    """GF(2^8) 乘法（不可约多项式 x^8+x^4+x^3+x+1）。"""
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return result


def _gf_inv(a: int) -> int:
    """GF(2^8) 乘法逆，0 的逆按定义取 0。"""
    if a == 0:
        return 0
    for cand in range(1, 256):
        if _gf_mul(a, cand) == 1:
            return cand
    raise AssertionError("GF(2^8) 逆元查找失败")


def _build_sbox() -> tuple[int, ...]:
    """按 FIPS-197 定义生成 S 盒：GF 求逆 + 仿射变换。

    程序生成而不是手抄常量表，避免抄错一位导致整条链路失效。
    """
    box = []
    for x in range(256):
        inv = _gf_inv(x)
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        box.append((s ^ 0x63) & 0xFF)
    return tuple(box)


_SBOX = _build_sbox()
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80,
         0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)


def _mul(a: int, b: int) -> int:
    return _gf_mul(a, b)


def _expand_key(key: bytes) -> tuple[list[list[int]], int]:
    """密钥扩展，支持 16/24/32 字节密钥。"""
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise ValueError("AES 密钥长度必须是 16、24 或 32 字节")
    nr = nk + 6
    words: list[list[int]] = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]              # RotWord
            temp = [_SBOX[b] for b in temp]          # SubWord
            temp[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    return words, nr


def _encrypt_block(block: bytes, words: list[list[int]], nr: int) -> bytes:
    """加密单个 16 字节分组，状态按 4 行 x 4 列存放。"""
    state = [list(block[r::4]) for r in range(4)]

    def add_round_key(rnd: int) -> None:
        for c in range(4):
            w = words[rnd * 4 + c]
            for r in range(4):
                state[r][c] ^= w[r]

    add_round_key(0)
    for rnd in range(1, nr + 1):
        for r in range(4):
            for c in range(4):
                state[r][c] = _SBOX[state[r][c]]
        for r in range(1, 4):
            state[r] = state[r][r:] + state[r][:r]
        if rnd != nr:                                  # 最后一轮不做 MixColumns
            for c in range(4):
                col = [state[r][c] for r in range(4)]
                state[0][c] = _mul(col[0], 2) ^ _mul(col[1], 3) ^ col[2] ^ col[3]
                state[1][c] = col[0] ^ _mul(col[1], 2) ^ _mul(col[2], 3) ^ col[3]
                state[2][c] = col[0] ^ col[1] ^ _mul(col[2], 2) ^ _mul(col[3], 3)
                state[3][c] = _mul(col[0], 3) ^ col[1] ^ col[2] ^ _mul(col[3], 2)
        add_round_key(rnd)

    out = bytearray(16)
    for r in range(4):
        for c in range(4):
            out[4 * c + r] = state[r][c]
    return bytes(out)


def aes_ecb_encrypt_hex(plaintext: str, key: str) -> str:
    """AES/ECB/PKCS7 加密，返回十六进制字符串。

    等价于教务登录页：
        key = CryptoJS.enc.Utf8.parse(verifycode*4)
        CryptoJS.AES.encrypt(src, key, {mode:ECB, padding:Pkcs7})
            .ciphertext.toString()
    """
    data = plaintext.encode("utf-8")
    pad = 16 - len(data) % 16
    data += bytes([pad]) * pad
    words, nr = _expand_key(key.encode("utf-8"))
    out = bytearray()
    for i in range(0, len(data), 16):
        out += _encrypt_block(data[i:i + 16], words, nr)
    return out.hex()


# --------------------------------------------------------------------------
# 绑定凭证的本地保护（HMAC-SHA256 派生密钥的 XOR 流 + 随机盐）
# 只用于把教务账号 / 密码加密落库，服务重启后自动重放登录恢复会话。
# 凭证不落到浏览器，密钥来自本站 SECRET_KEY（与 JWT 同一把本地密钥）。
# --------------------------------------------------------------------------

import hashlib
import hmac


def _credential_stream(salt: bytes, length: int) -> bytes:
    """用 HMAC 派生一个伪随机密钥流（CTR 分段，无状态可复现）。"""
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(settings.secret_key.encode("utf-8"),
                        salt + counter.to_bytes(4, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def encrypt_credential(plaintext: str) -> str:
    """保护凭证，返回 base64(盐 + 密文)；失败返回空串。"""
    try:
        salt = os.urandom(16)
        data = plaintext.encode("utf-8")
        stream = _credential_stream(salt, len(data))
        body = bytes(a ^ b for a, b in zip(data, stream))
        return base64.b64encode(salt + body).decode("ascii")
    except Exception:
        return ""


def decrypt_credential(token: str) -> str:
    """还原 encrypt_credential 保护的凭证；失败抛 ValueError。"""
    raw = base64.b64decode(token, validate=True)
    if len(raw) < 17:
        raise ValueError("凭证长度不正确")
    salt, body = raw[:16], raw[16:]
    stream = _credential_stream(salt, len(body))
    data = bytes(a ^ b for a, b in zip(body, stream))
    return data.decode("utf-8")


# --------------------------------------------------------------------------
# 带 Cookie 的 HTTP 客户端
# --------------------------------------------------------------------------

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")

_DROP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-encoding",
    "content-length", "set-cookie",
}


class JwcError(Exception):
    """教务系统交互失败，message 会原样展示给前端。"""


class JwcResponse:
    def __init__(self, status, headers, body, final_url):
        self.status = status
        self.headers = headers
        self.body = body
        self.final_url = final_url

    @property
    def content_type(self) -> str:
        for key, value in self.headers:
            if key.lower() == "content-type":
                return value
        return "application/octet-stream"

    @property
    def text(self) -> str:
        match = re.search(r"charset=([\w-]+)", self.content_type, re.I)
        charset = match.group(1) if match else "utf-8"
        return self.body.decode(charset, errors="replace")


class JwcSession:
    """一次教务系统登录会话（持有 JSESSIONID）。"""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.created_at = time.time()
        self.logged_in = False
        self.account = ""
        self.home_url = ""
        self.schedule_urls: list[str] = []
        self.schedule_page = ""
        self.xnxqdm = ""
        self.zc = ""

    def snapshot(self) -> dict:
        """导出可落库的会话快照（Cookie 列表 + 关键状态）。"""
        cookies = [
            {"name": c.name, "value": c.value, "domain": c.domain,
             "path": c.path, "secure": c.secure, "expires": c.expires}
            for c in self.jar
        ]
        return {
            "account": self.account,
            "home_url": self.home_url,
            "schedule_urls": self.schedule_urls,
            "schedule_page": self.schedule_page,
            "xnxqdm": self.xnxqdm,
            "zc": self.zc,
            "cookies": cookies,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "JwcSession":
        session = cls(settings.jwc_base_url)
        session.account = snap.get("account", "")
        session.home_url = snap.get("home_url", "")
        session.schedule_urls = list(snap.get("schedule_urls", []))
        session.schedule_page = snap.get("schedule_page", "")
        session.xnxqdm = snap.get("xnxqdm", "")
        session.zc = snap.get("zc", "")
        for c in snap.get("cookies", []):
            cookie = http.cookiejar.Cookie(
                version=0, name=c["name"], value=c["value"],
                port=None, port_specified=False,
                domain=c.get("domain", ""), domain_specified=bool(c.get("domain")),
                domain_initial_dot=False, path=c.get("path", "/"),
                path_specified=True, secure=bool(c.get("secure")),
                expires=c.get("expires"), discard=False, comment=None,
                comment_url=None, rest={}, rfc2109=False,
            )
            session.jar.set_cookie(cookie)
        session.logged_in = True
        return session

    def request(self, path, *, method="GET", data=None,
                content_type=None, referer=None, timeout=None) -> JwcResponse:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        if timeout is None:
            timeout = settings.jwc_timeout
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        headers = {
            "User-Agent": UA,
            "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                       "image/avif,image/webp,*/*;q=0.8"),
            "Accept-Language": "zh-CN,zh;q=0.9",
            # 教务系统对 .action 接口校验 AJAX 标识，缺了会直接 404
            "X-Requested-With": "XMLHttpRequest",
        }
        if referer:
            headers["Referer"] = referer
        if content_type:
            headers["Content-Type"] = content_type

        req = urllib.request.Request(url, data=data, method=method.upper())
        for key, value in headers.items():
            req.add_header(key, value)

        with opener.open(req, timeout=timeout) as resp:
            return JwcResponse(
                status=resp.status,
                headers=[(k, v) for k, v in resp.headers.items()
                         if k.lower() not in _DROP_HEADERS],
                body=resp.read(),
                final_url=resp.geturl(),
            )


# --------------------------------------------------------------------------
# 会话仓库：本地用户 id -> 教务会话
# --------------------------------------------------------------------------

_SESSIONS: dict[int, JwcSession] = {}
_CAPTCHA_SESSIONS: dict[str, tuple[JwcSession, float]] = {}
_CAPTCHA_RAW: dict[str, JwcResponse] = {}
_CAPTCHA_TTL = 300.0


def get_session(user_id: int) -> JwcSession | None:
    session = _SESSIONS.get(user_id)
    if session and time.time() - session.created_at > 6 * 3600:
        _SESSIONS.pop(user_id, None)      # 教务侧会话已超时
        return None
    return session


def restore_session(user_id: int) -> JwcSession | None:
    """内存会话失效时，用数据库里保存的教务会话快照恢复。

    恢复成功会把会话放回内存仓库；快照缺失 / 解密失败 / 教务会话已失效时
    返回 None，前端按未绑定引导重新绑定。
    """
    existing = get_session(user_id)
    if existing is not None:
        return existing

    from . import database
    binding = database.get_jwc_binding(user_id)
    if binding is None:
        return None
    try:
        snap = json.loads(decrypt_credential(binding["cred_encrypted"]))
        session = JwcSession.from_snapshot(snap)
    except (ValueError, AttributeError, IndexError, json.JSONDecodeError):
        return None

    # 探活：用独立 opener（不回写 Cookie）请求首页，被踢回登录页则判定失效。
    # 不能复用 session.request，否则未登录响应里的新 JSESSIONID 会覆盖
    # 快照里保存的登录态 Cookie。
    try:
        probe = http.cookiejar.CookieJar()
        for c in session.jar:
            probe.set_cookie(c)
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(probe))
        url = session.home_url or session.base_url + "/"
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": session.base_url + "/",
            "X-Requested-With": "XMLHttpRequest",
        })
        with opener.open(req, timeout=settings.jwc_timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        if is_blocked_page(text) or "login" in text[:500].lower():
            return None
    except (urllib.error.URLError, OSError, JwcError):
        # 网络抖动时先沿用快照，交给后续课表请求再判断
        pass

    _SESSIONS[user_id] = session
    return session


def put_session(user_id: int, session: JwcSession) -> None:
    _SESSIONS[user_id] = session


def drop_session(user_id: int) -> None:
    _SESSIONS.pop(user_id, None)


def _clean_expired_captchas() -> None:
    now = time.time()
    for key in [k for k, (_, ts) in _CAPTCHA_SESSIONS.items()
                if now - ts > _CAPTCHA_TTL]:
        _CAPTCHA_SESSIONS.pop(key, None)
        _CAPTCHA_RAW.pop(key, None)


def origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""


# --------------------------------------------------------------------------
# 验证码 / 登录 / 课表
# --------------------------------------------------------------------------

SCHEDULE_KEYWORDS = ("课表", "课程表", "kbcx", "kcb", "xskb", "querykb",
                     "course", "schedule", "timetable")

# 不再盲猜路径：教务系统对连续访问不存在路径的来源会封禁 24 小时。
# 课表地址只有两个来源：菜单里解析出的链接，或 .env 手工指定的 JWC_SCHEDULE_URL。

_ASSET_RE = re.compile(r"\.(css|js|png|jpe?g|gif|ico|svg|woff2?)(\?|$)", re.I)


def _extract_paths(text: str) -> list[str]:
    """提取页面文本里所有以 / 开头的路径。

    先处理 JSON 里的 \\/ 转义（教务菜单常以 {"url":"\\/new\\/xxx"} 形式出现），
    否则这类链接会整个漏掉。
    """
    normalized = text.replace("\\/", "/")
    found: list[str] = []
    for m in re.finditer(r"""["'(]((?:/[A-Za-z0-9\-._~%!]+)+)""", normalized):
        path = m.group(1)
        if path not in found:
            found.append(path)
    return found


def new_captcha_session(key: str) -> JwcSession:
    """取一张教务验证码图片。

    顺序很重要：必须先访问首页拿到 JSESSIONID，再请求 /yzm，
    否则教务系统会把这次请求当成非法访问。
    """
    _clean_expired_captchas()
    session = JwcSession(settings.jwc_base_url)
    try:
        session.request("/")
        resp = session.request("/yzm?d=" + str(int(time.time() * 1000)),
                               referer=f"{session.base_url}/")
    except (urllib.error.URLError, OSError) as exc:
        raise JwcError(f"连不上教务系统（{settings.jwc_base_url}）：{exc}") from exc

    if resp.status != 200:
        raise JwcError(f"教务系统验证码接口返回 HTTP {resp.status}")
    if "image" not in resp.content_type.lower():
        # 教务系统认为本机异常时，会返回"禁止访问"页面而不是图片
        raise JwcError(
            "教务系统验证码接口没有返回图片（返回 "
            + (resp.content_type or "未知类型")
            + "），本机可能被教务系统临时限制。"
            "请改用页面上的「教务原站」窗口登录查看课表。"
        )
    _CAPTCHA_SESSIONS[key] = (session, time.time())
    _CAPTCHA_RAW[key] = resp
    return session


def get_captcha_image(key: str) -> JwcResponse:
    item = _CAPTCHA_RAW.get(key)
    if item is None:
        raise JwcError("验证码已失效，请重新获取")
    return item


def _do_login_request(session: JwcSession, account: str, password: str,
                      verifycode: str) -> JwcSession:
    """向教务 /new/login 提交一次登录并校验返回。"""
    code = verifycode.strip()
    body = urllib.parse.urlencode({
        "account": account.strip(),
        "pwd": aes_ecb_encrypt_hex(password, code * 4),
        "verifycode": code,
    }).encode("ascii")

    try:
        resp = session.request("/new/login", method="POST", data=body,
                               content_type="application/x-www-form-urlencoded; charset=UTF-8",
                               referer=f"{session.base_url}/")
    except (urllib.error.URLError, OSError) as exc:
        raise JwcError(f"连不上教务系统（{settings.jwc_base_url}）：{exc}") from exc

    try:
        payload = json.loads(resp.text or "{}")
    except json.JSONDecodeError:
        raise JwcError("教务系统登录接口返回了非 JSON 内容，可能改版或被限流") from None

    code_value = payload.get("code", -1)
    if not isinstance(code_value, int) or code_value < 0:
        raise JwcError(payload.get("message") or "教务系统登录失败")

    session.logged_in = True
    session.account = account.strip()

    # 登录接口返回的落地地址可能是相对形式（如 login!welcome.action），
    # 必须用 urljoin 解析成完整地址；之前只认 http 开头的写法会把
    # 首页错认成登录页，导致后续抓课表全部打在登录页上。
    target = payload.get("data")
    if isinstance(target, str) and target.strip():
        session.home_url = urllib.parse.urljoin(
            session.base_url + "/", target.strip()
        )
    else:
        session.home_url = session.base_url + "/"
    _discover_schedule_links(session)
    return session


def login(key: str, account: str, password: str, verifycode: str) -> JwcSession:
    """用学号 + 教务密码 + 验证码登录教务系统。"""
    _clean_expired_captchas()
    stored = _CAPTCHA_SESSIONS.pop(key, None)
    _CAPTCHA_RAW.pop(key, None)
    if stored is None:
        raise JwcError("验证码已过期，请重新获取验证码")

    session = stored[0]          # 复用取验证码时的会话，JSESSIONID 必须一致
    return _do_login_request(session, account.strip(), password, verifycode)


def save_session_snapshot(user_id: int, session: JwcSession) -> None:
    """把当前教务会话（JSESSIONID 等 Cookie）加密落库。

    教务登录强制图片验证码、且密码加密密钥随验证码变化，后端无法脱离
    验证码静默重放登录；因此持久化的是教务侧会话本身，服务重启后用
    保存的 JSESSIONID 直接沿用，教务会话失效后再引导重新绑定。
    """
    from . import database
    snap = json.dumps(session.snapshot(), ensure_ascii=False)
    encrypted = encrypt_credential(snap)
    if encrypted:
        database.upsert_jwc_binding(user_id, session.account, encrypted)


def _discover_schedule_links(session: JwcSession) -> None:
    """登录成功后找出课表页面地址。

    来源只有两类，都不存在"猜不存在的路径"的行为：
      1. .env 里手工指定的 JWC_SCHEDULE_URL（最可靠，抓包一次即可得到）；
      2. 首页（含菜单 JSON）里解析出的、带课表关键词的链接。
    """
    links: list[str] = []

    # 手工配置支持多个候选地址（逗号或分号分隔），逐个尝试。
    for item in re.split(r"[,;，；]", settings.jwc_schedule_url):
        item = item.strip()
        if not item:
            continue
        links.append(item if item.startswith("http")
                     else f"{session.base_url}{item}")

    try:
        html = session.request(session.home_url,
                               referer=f"{session.base_url}/").text
    except (urllib.error.URLError, OSError):
        html = ""

    # 菜单是登录后经 AJAX 加载的，接口 /new/menu 真实存在，一并扫描。
    # 注意：只请求确实存在的地址，绝不探测猜测路径（会触发封禁）。
    try:
        menu = session.request("/new/menu",
                               referer=session.home_url).text
        html += "\n" + menu
    except (urllib.error.URLError, OSError):
        pass

    for path in _extract_paths(html):
        low = path.lower()
        if low.startswith("/static") or _ASSET_RE.search(low) or "logout" in low:
            continue
        if any(word in low for word in SCHEDULE_KEYWORDS):
            full = urllib.parse.urljoin(session.home_url, path)
            if full not in links:
                links.append(full)

    session.schedule_urls = links[:8]


# --------------------------------------------------------------------------
# 把教务页面的 <table> 解析成网格
# --------------------------------------------------------------------------

class _TableParser(HTMLParser):
    """提取页面里的表格，并把 rowspan / colspan 展开成完整网格。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._depth = 0
        self._rows: list[list[dict]] = []
        self._row: list[dict] | None = None
        self._cell: dict | None = None
        self._buffer: list[str] = []
        self._meta: tuple[str, str] = ("", "")
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._rows = []
                self._meta = (a.get("id", ""), a.get("class", ""))
        elif self._depth and tag == "tr":
            self._row = []
        elif self._depth and tag in ("td", "th"):
            if self._row is None:
                self._row = []
            span = int(a.get("rowspan") or 1)
            self._cell = {"text": "", "colspan": int(a.get("colspan") or 1),
                          "rowspan_left": span}
            self._buffer = []
        elif self._cell is not None and tag == "br":
            self._buffer.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in ("td", "th") and self._cell is not None:
            self._cell["text"] = re.sub(
                r"[ \t]+", " ", "".join(self._buffer)).strip()
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self._rows.append(self._row)
            self._row = None
        elif tag == "table":
            if self._depth == 1:
                grid = _expand(self._rows)
                if any(any(r for r in row) for row in grid):
                    self.tables.append({"id": self._meta[0],
                                        "className": self._meta[1],
                                        "grid": grid})
                self._rows = []
            self._depth = max(0, self._depth - 1)

    def handle_data(self, data):
        if self._cell is not None and not self._skip:
            self._buffer.append(data)


def _expand(rows: list[list[dict]]) -> list[list[str]]:
    """展开 rowspan / colspan，返回二维文本网格。"""
    grid: list[list[str]] = []
    carry: dict[int, tuple[int, str]] = {}
    for row in rows:
        out: list[str] = []
        col = 0
        cells = list(row)
        while cells or col in carry:
            if col in carry:
                left, text = carry[col]
                out.append(text)
                if left <= 1:
                    del carry[col]
                else:
                    carry[col] = (left - 1, text)
                col += 1
                continue
            cell = cells.pop(0)
            for i in range(cell["colspan"]):
                out.append(cell["text"])
                if cell["rowspan_left"] > 1:
                    carry[col + i] = (cell["rowspan_left"] - 1, cell["text"])
            col += cell["colspan"]
        grid.append(out)

    width = max((len(r) for r in grid), default=0)
    return [r + [""] * (width - len(r)) for r in grid]


def parse_tables(html: str) -> list[dict]:
    parser = _TableParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:                       # 页面结构异常也不能整体失败
        return parser.tables
    return parser.tables


def is_blocked_page(text: str) -> bool:
    """教务系统未登录 / 无权限时返回的统一提示页。"""
    return "禁止访问" in text[:2000]


# 节次代码 -> 大节编号与时间段（与前端 local-schedule.js 的 SLOTS 对齐）
_JCDM_SLOTS = {
    "01,02": ("0102", "8:00-9:30"),
    "03,04": ("0304", "9:50-11:20"),
    "06,07": ("0607", "14:00-15:30"),
    "08,09": ("0809", "15:50-17:20"),
    "11,12": ("1112", "18:30-20:00"),
}
# 单日多小节连排（如 06,07,08,09）按首尾归到对应大节
_JCDM_FALLBACK = {"01": "0102", "02": "0102", "03": "0304", "04": "0304",
                  "06": "0607", "07": "0607", "08": "0809", "09": "0809",
                  "11": "1112", "12": "1112"}
_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _slot_for_jcdm(jcdm2: str) -> tuple[str, str]:
    """把 jcdm2（如 '01,02'）映射成 (大节编号, 时间段)。"""
    key = ",".join(p.strip() for p in (jcdm2 or "").split(",") if p.strip())
    if key in _JCDM_SLOTS:
        return _JCDM_SLOTS[key]
    first = key.split(",")[0] if key else ""
    return _JCDM_FALLBACK.get(first, (key or "0102", ""))


def _clean_room(room: str) -> str:
    """教室字段清理：去掉尾部『教室』字样、统一分隔符。"""
    room = (room or "").strip().replace("\\", "/")
    room = re.sub(r"教室$", "", room).strip()
    return room


def build_grid_from_kbxx(courses: list[dict]) -> list[list[str]]:
    """把 getKbRq / kbxx 课程数组归一成 节次×星期 的标准网格。

    输出首行 [节次, 周一…周日]，每个单元格为『课程名\n教室』；
    同一格多门课用空行分隔。
    """
    # 收集每个 (大节, 星期) 下的课程条目，保持顺序、去重
    cells: dict[tuple[str, int], list[dict]] = {}
    slot_order: list[str] = []
    seen: set[tuple[str, int, str]] = set()

    for item in courses:
        name = (item.get("kcmc") or "").strip()
        if not name:
            continue
        try:
            weekday = int(str(item.get("xq") or "0"))
        except ValueError:
            continue
        if not 1 <= weekday <= 7:
            continue
        slot_id, _ = _slot_for_jcdm(item.get("jcdm2", ""))
        if slot_id not in slot_order:
            slot_order.append(slot_id)
        room = _clean_room(item.get("jxcdmc", ""))
        key = (slot_id, weekday - 1, name)
        if key in seen:
            continue
        seen.add(key)
        cells.setdefault((slot_id, weekday - 1), []).append(
            {"name": name, "room": room})

    slot_order.sort()
    header = ["节次", *_WEEKDAYS]
    grid = [header]
    for slot_id in slot_order:
        slot_time = next((t for sid, t in _JCDM_SLOTS.values() if sid == slot_id), "")
        row = [f"{slot_id} {slot_time}".strip()]
        for day in range(7):
            entries = cells.get((slot_id, day), [])
            if not entries:
                row.append("")
                continue
            blocks = [f"{e['name']}\n{e['room']}" if e["room"] else e["name"]
                      for e in entries]
            row.append("\n\n".join(blocks))
        grid.append(row)
    return grid


def _discover_term_and_week(session: JwcSession) -> None:
    """从课表主框架页提取默认学期码 xnxqdm 与周次 zc，回填到会话。"""
    if session.xnxqdm and session.zc:
        return
    candidates = [u for u in session.schedule_urls if "xsgrkbMain" in u]
    path = candidates[0] if candidates else "/xsgrkbcx!xsgrkbMain.action"
    try:
        resp = session.request(path, referer=session.home_url)
        text = resp.text or ""
    except (urllib.error.URLError, OSError, JwcError):
        return
    m = re.search(r"xnxqdm['\"]?\s*[:=]\s*['\"]?(\d{6})", text)
    if m:
        session.xnxqdm = m.group(1)
    m = re.search(r"zc['\"]?\s*[:=]\s*['\"]?(\d{1,2})", text)
    if m:
        session.zc = m.group(1)


def fetch_kbxx_json(session: JwcSession, xnxqdm: str = "", zc: str = "") -> list[dict]:
    """请求教务课表数据接口 getKbRq.action，返回课程数组。

    返回结构为 [[课程...], [日期...]]；解析失败抛 JwcError。
    """
    _discover_term_and_week(session)
    xnxqdm = xnxqdm or session.xnxqdm
    zc = zc or session.zc
    params = []
    if xnxqdm:
        params.append(f"xnxqdm={xnxqdm}")
    if zc:
        params.append(f"zc={zc}")
    query = "&".join(params)
    path = "/xsgrkbcx!getKbRq.action" + (f"?{query}" if query else "")
    try:
        resp = session.request(path, referer=session.schedule_page or session.home_url)
    except (urllib.error.URLError, OSError) as exc:
        raise JwcError(f"连接教务课表接口失败：{exc}") from exc

    text = resp.text or ""
    if resp.status >= 400 or is_blocked_page(text):
        raise JwcError("教务课表接口无权限或已封禁，请重新绑定教务系统")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        raise JwcError("教务课表接口返回了非 JSON 内容，可能系统改版")

    courses = []
    if isinstance(payload, list) and payload and isinstance(payload[0], list):
        courses = payload[0]
    elif isinstance(payload, list):
        courses = payload
    if not isinstance(courses, list):
        courses = []
    return courses


def pick_schedule_url(session: JwcSession) -> tuple[str, list[dict], str]:
    """依次尝试候选地址，返回第一个能解析出表格的课表页（HTML 兜底）。"""
    errors: list[str] = []
    for url in session.schedule_urls:
        try:
            resp = session.request(url, referer=session.home_url)
        except (urllib.error.URLError, OSError) as exc:
            errors.append(f"{url}: {exc}")
            continue
        text = resp.text
        if resp.status >= 400 or is_blocked_page(text):
            errors.append(f"{url}: HTTP {resp.status} 或无权限")
            continue
        tables = parse_tables(text)
        if tables:
            session.schedule_page = url
            return url, tables, ""
        errors.append(f"{url}: 页面没有可解析的表格")
    return "", [], "；".join(errors)


def fetch_schedule(user_id: int, xnxqdm: str = "", zc: str = "") -> dict:
    session = get_session(user_id)
    if session is None or not session.logged_in:
        raise JwcError("还没有绑定教务系统账号，请先在页面上绑定学号")

    # 优先：教务课表数据接口返回 JSON，直接归一成标准周课表网格。
    try:
        courses = fetch_kbxx_json(session, xnxqdm, zc)
        grid = build_grid_from_kbxx(courses)
        if any(any(r[1:]) for r in grid[1:]):
            return {
                "source": "/xsgrkbcx!getKbRq.action",
                "account": session.account,
                "tables": [{"id": "jwc", "className": "jwc", "grid": grid}],
                "candidates": session.schedule_urls,
                "note": "",
                "courseCount": len(courses),
            }
    except JwcError:
        courses = []

    # 兜底：解析候选 HTML 页面里的表格（旧逻辑）。
    url, tables, err = pick_schedule_url(session)
    if not tables:
        raise JwcError(err or "没能从教务系统取到课表数据")
    return {
        "source": url,
        "account": session.account,
        "tables": tables,
        "candidates": session.schedule_urls,
        "note": err,
    }
