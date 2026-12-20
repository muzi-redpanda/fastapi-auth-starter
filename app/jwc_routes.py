"""教务系统 / 课表相关路由（挂在 /api/jwc 下）。

这些接口都要求先登录本站（复用 app.main.get_current_user），之后再用本人
学号绑定教务系统账号。教务系统的 JSESSIONID 只保存在后端内存里，
按本地用户隔离，既不下发给浏览器，也不写进数据库。
"""

from __future__ import annotations

import base64
import secrets
import sqlite3
import time
import urllib.error

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from . import database, jwc
from .config import settings

router = APIRouter(prefix="/api/jwc", tags=["教务系统 / 课表"])

# 放在 router 之后导入：app.main 会 include_router 本模块，
# 先导入会拿到半初始化的模块。
from .main import get_current_user  # noqa: E402

# 绑定接口单独限流，不占用注册/登录额度：每个用户每分钟最多 6 次。
_BIND_LIMIT_PER_MINUTE = 6
_bind_hits: dict[int, list[float]] = {}


def _bind_rate_limit(user_id: int) -> None:
    now = time.monotonic()
    hits = [t for t in _bind_hits.get(user_id, []) if now - t < 60]
    if len(hits) >= _BIND_LIMIT_PER_MINUTE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="绑定教务账号太频繁，请稍后再试",
            headers={"Retry-After": "60"},
        )
    hits.append(now)
    _bind_hits[user_id] = hits


def _fail(exc: Exception) -> None:
    """教务侧的失败统一转成 502，detail 可直接展示给前端。"""
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
    ) from exc


def resolve_embed_user(request: Request):
    """解析 iframe 场景下的用户，令牌无效时返回 None（不抛异常）。

    令牌来源：URL 查询参数 ?token= 或 /page 下发的 jwc_embed Cookie。
    """
    from .security import decode_access_token
    from . import database

    token = request.query_params.get("token", "") or request.cookies.get("jwc_embed", "")
    user_id = decode_access_token(token) if token else None
    if user_id is None:
        return None
    return database.get_user_by_id(user_id)


def get_user_for_embed(request: Request) -> sqlite3.Row:
    """iframe 专用鉴权。

    浏览器给 iframe 及页内子资源请求加不上 Authorization 头，
    所以教务页面相关接口额外支持两种途径（校验逻辑与请求头方式完全一致，
    都是本站签发的 JWT）：
      1. URL 查询参数 ?token=<access_token>
      2. /page 首次访问时下发的 jwc_embed Cookie（覆盖页内 css/js/接口请求）
    """
    user = resolve_embed_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录状态无效或已过期，请重新登录",
        )
    return user


def _require_session(user_id: int) -> jwc.JwcSession:
    session = jwc.get_session(user_id)
    if session is None or not session.logged_in:
        # 内存会话丢了（重启 / 过期），尝试用已保存的凭证自动恢复
        session = jwc.restore_session(user_id)
    if session is None or not session.logged_in:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail="还没有绑定教务系统账号，请先绑定学号",
        )
    return session


class BindRequest(BaseModel):
    account: str = Field(
        ..., min_length=2, max_length=32,
        description="教务系统账号（学号）", examples=["2025010101"],
    )
    password: str = Field(..., min_length=1, max_length=64, description="教务系统密码")
    verifycode: str = Field(..., min_length=1, max_length=8, description="验证码图片上的字符")
    captcha_key: str = Field(
        ..., min_length=16, max_length=64,
        description="调用 /api/jwc/captcha 时拿到的 captcha_key",
    )


@router.get("/captcha", summary="获取教务系统验证码")
def captcha(user: sqlite3.Row = Depends(get_current_user)) -> dict:
    """返回教务系统验证码图片（base64）与登录时要一起提交的 captcha_key。

    验证码和教务系统的 JSESSIONID 在后端一一对应，所以必须先取码、
    再带同一个 captcha_key 登录；换 key 或超过 5 分钟都要重新取码。
    """
    key = secrets.token_urlsafe(24)
    try:
        jwc.new_captcha_session(key)
        image = jwc.get_captcha_image(key)
    except jwc.JwcError as exc:
        _fail(exc)

    return {
        "captcha_key": key,
        "content_type": image.content_type or "image/jpeg",
        "image_base64": base64.b64encode(image.body).decode("ascii"),
        "tip": "验证码来自教务系统，5 分钟内有效",
    }


@router.post("/bind", summary="绑定教务系统账号（登录教务系统）")
def bind(payload: BindRequest,
         user: sqlite3.Row = Depends(get_current_user)) -> dict:
    """用学号 + 密码 + 验证码登录教务系统，成功后把会话留在后端并持久化绑定。"""
    _bind_rate_limit(user["id"])
    try:
        session = jwc.login(payload.captcha_key, payload.account,
                            payload.password, payload.verifycode)
    except jwc.JwcError as exc:
        _fail(exc)

    jwc.put_session(user["id"], session)

    # 教务会话（JSESSIONID）加密落库：重启 / 重新登录本站后自动沿用，
    # 无需再次绑定；教务会话失效后再引导重新绑定。
    jwc.save_session_snapshot(user["id"], session)

    note = "已连接教务系统，绑定已保存，下次登录无需重新绑定"
    if not session.schedule_urls:
        note = "教务系统登录成功，但没能定位到课表页面，请重新绑定或刷新重试"
    return {"bound": True, "account": session.account, "note": note,
            "candidates": session.schedule_urls[:10]}


@router.get("/status", summary="查询教务系统绑定状态")
def bind_status(user: sqlite3.Row = Depends(get_current_user)) -> dict:
    session = jwc.get_session(user["id"])
    if session is None or not session.logged_in:
        session = jwc.restore_session(user["id"])
    if session is None or not session.logged_in:
        # 数据库里仍有绑定记录（只是本次自动恢复失败，如密码已改），
        # 前端据此提示重新绑定，而不是当成从未绑定。
        binding = database.get_jwc_binding(user["id"])
        return {"bound": False, "base": settings.jwc_base_url,
                "remembered": binding is not None,
                "account": binding["jwc_account"] if binding else ""}
    return {
        "bound": True,
        "account": session.account,
        "schedulePage": session.schedule_page,
        "candidates": session.schedule_urls[:10],
        "base": settings.jwc_base_url,
    }


@router.get("/schedule", summary="抓取并解析教务系统课表")
def schedule(user: sqlite3.Row = Depends(get_current_user)) -> dict:
    """返回结构化课表表格；同时给出 iframe 用的教务原始页面地址作为兜底。"""
    _require_session(user["id"])          # 未绑定 -> 412，前端据此引导去绑定
    try:
        data = jwc.fetch_schedule(user["id"])
    except jwc.JwcError as exc:
        _fail(exc)
    data["iframePath"] = "/api/jwc/page"
    return data


@router.get("/page", summary="教务课表原始页面（供 iframe 嵌入）")
def page(request: Request,
         user: sqlite3.Row = Depends(get_user_for_embed)) -> Response:
    """用后端保存的教务会话取回课表页，并把相对资源改写到本机代理下。

    解析不出结构化表格时，前端会退回这个视图，看到的仍是教务系统真实页面。
    首次经 ?token= 鉴权成功后下发 jwc_embed Cookie，
    页面里的 css / js / 图片等子请求也能通过 /proxy 的鉴权。
    """
    session = _require_session(user["id"])
    url = session.schedule_page or session.home_url
    try:
        resp = session.request(url, referer=session.home_url)
        text = resp.text
        if resp.status >= 400 or jwc.is_blocked_page(text):
            found, _, _ = jwc.pick_schedule_url(session)
            if found:
                resp = session.request(found, referer=session.home_url)
                text = resp.text
                url = found
    except (jwc.JwcError, urllib.error.URLError, OSError) as exc:
        _fail(jwc.JwcError(f"教务系统页面抓取失败：{exc}"))

    if "<html" in text[:3000].lower():
        text = _rewrite_html(text, url)

    out = Response(content=text.encode("utf-8", errors="replace"),
                   media_type="text/html; charset=utf-8")
    out.headers["Cache-Control"] = "no-store"
    out.headers["X-Jwc-Url"] = url
    token = request.query_params.get("token", "")
    if token:
        out.set_cookie("jwc_embed", token, httponly=True, samesite="strict",
                       max_age=86400)
    return out


@router.get("/proxy/{path:path}", summary="代理教务系统的静态资源")
def proxy(path: str, request: Request,
          user: sqlite3.Row = Depends(get_user_for_embed)) -> Response:
    """把课表页面引用的 css / js / 图片等 GET 请求转发到教务系统。

    鉴权走 jwc_embed Cookie 或 ?token=（由 /page 首次访问时下发），
    因为 iframe 内的子资源请求同样带不了 Authorization 头。
    """
    session = _require_session(user["id"])

    if path.startswith("http://") or path.startswith("https://"):
        target = path                       # 已被改写为完整教务地址
    else:
        target = "/" + path.lstrip("/")
    if request.url.query:
        target = f"{target}?{request.url.query}"

    try:
        resp = session.request(target,
                               referer=session.schedule_page or session.home_url)
    except (jwc.JwcError, urllib.error.URLError, OSError) as exc:
        _fail(jwc.JwcError(f"教务资源请求失败：{exc}"))

    out = Response(content=resp.body, status_code=resp.status)
    for key, value in resp.headers:
        if key.lower() in ("content-type", "cache-control"):
            out.headers[key] = value
    return out


@router.delete("/bind", summary="解除教务系统账号绑定")
def unbind(user: sqlite3.Row = Depends(get_current_user)) -> dict:
    jwc.drop_session(user["id"])
    database.delete_jwc_binding(user["id"])
    _bind_hits.pop(user["id"], None)
    return {"bound": False}


def _rewrite_html(html: str, page_url: str) -> str:
    """把页面里的相对地址改写到本机代理前缀下，保证 iframe 内资源能加载。"""
    prefix = "/api/jwc/proxy"
    html = html.replace(settings.jwc_base_url, prefix + settings.jwc_base_url)

    origin = jwc.origin_of(page_url)
    for quote in ('"', "'"):
        html = html.replace(f"href={quote}/", f"href={quote}{prefix}/")
        html = html.replace(f"src={quote}/", f"src={quote}{prefix}/")
        if origin:
            html = html.replace(f"href={quote}{origin}/", f"href={quote}{prefix}{origin}/")
            html = html.replace(f"src={quote}{origin}/", f"src={quote}{prefix}{origin}/")
    html = html.replace("url(/", f"url({prefix}/")
    return html
