"""FastAPI 应用入口：注册、登录与当前用户信息。"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import EmailStr, TypeAdapter, ValidationError

from . import database
from .config import BASE_DIR, settings
from .rate_limit import rate_limit
from .schemas import AuthResponse, LoginRequest, RegisterRequest, UserOut
from .security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

logger = logging.getLogger("uvicorn.error")

WEB_DIR = BASE_DIR / "web"
bearer_scheme = HTTPBearer(auto_error=False)
email_adapter = TypeAdapter(EmailStr)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    logger.info("SQLite 数据库：%s", settings.database_path)
    yield


app = FastAPI(
    title=settings.app_name,
    description=(
        "一个基于 FastAPI + SQLite 的登录注册后端示例。"
        "支持注册、登录、JWT 鉴权和限流，API 文档可直接在 /docs 调试；"
        "/test 是接口测试页，前端页面放在 web/ 下，通过 /web/文件名.html 访问。"
    ),
    version="1.0.0",
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 自己创建的页面放在 web/ 目录，通过 /web/文件名.html 访问；这样 start.bat 即可运行多页面。
app.mount("/web", StaticFiles(directory=WEB_DIR, html=True), name="web")


# 本地路由白名单：除这些前缀外的所有请求（如教务页面的 /xxx.action、/static/...）
# 都会被转发到教务系统，供课表 iframe 内 JS 发出的子请求使用。
_LOCAL_PREFIXES = ("/web", "/api", "/docs", "/redoc", "/openapi.json",
                   "/test", "/favicon.ico")

# 转发黑名单：即使教务页面里出现这些请求也绝不代做，
# 防止误触发登录（验证码错会锁定教务账号）、改密、登出等副作用。
_JWC_DENY = ("login", "logout", "pwd", "password", "yzm", "register",
             "fetch", "sso")

# 黑名单豁免：教务页面加载时必调的只读心跳/菜单类接口，
# 名字里带 login 但没有任何写副作用。不豁免会被上面的拦截回
# code=-1，教务页面就弹出"请稍后重试"的报错层。
_JWC_DENY_ALLOW = ("getonlinecount", "keepalive", "welcome", "getmenu",
                   "ismenuvalid", "getremind", "notice")


@app.middleware("http")
async def jwc_root_passthrough(request: Request, call_next):
    """把非本地路由的教务请求透传给教务系统。

    教务课表页是 JS 动态渲染的：它发出的 AJAX（/xxx.action，含 POST）
    和静态资源（/static/...）用的是根路径。iframe 经 /api/jwc/page 嵌入
    并带 jwc_embed Cookie 时，这些请求会打到本机服务器；若不接管就 404，
    教务页面渲染不出课表。此处用该用户已登录的教务会话原样转发。

    安全边界：
      - 只读优先：GET 全放行（限非本地路由 + 有效嵌入凭证）；
      - POST 仅当路径不含黑名单关键词（登录/密码/登出等）才转发；
      - 其余方法（PUT/DELETE 等）一律不转发。
    """
    path = request.url.path
    method = request.method.upper()
    low = path.lower()

    deny = any(word in low for word in _JWC_DENY) and \
        not any(word in low for word in _JWC_DENY_ALLOW)
    allowed = (method == "GET") or (method == "POST" and not deny)

    if allowed and not path.startswith(_LOCAL_PREFIXES) and request.cookies.get("jwc_embed"):
        from . import jwc
        from .jwc_routes import resolve_embed_user

        user = resolve_embed_user(request)          # 无效令牌解析为 None
        session = jwc.get_session(user["id"]) if user else None
        if session is not None and session.logged_in:
            target = path + (("?" + str(request.url.query)) if request.url.query else "")
            body = await request.body() if method == "POST" else None
            ctype = request.headers.get("content-type")
            try:
                resp = session.request(
                    target, method=method, data=body or None,
                    content_type=ctype,
                    referer=session.schedule_page or session.home_url,
                )
                from fastapi import Response as _Response
                out = _Response(content=resp.body, status_code=resp.status)
                for key, value in resp.headers:
                    if key.lower() in ("content-type", "cache-control"):
                        out.headers[key] = value
                return out
            except Exception:
                pass    # 转发失败按普通 404 处理，不影响本地路由
    # iframe 内被拦截的敏感请求（登录等）：回明确提示而不是 404，
    # 避免用户在嵌入页面里误操作教务账号。
    if method == "POST" and deny and not path.startswith(_LOCAL_PREFIXES) \
            and request.cookies.get("jwc_embed"):
        from fastapi import Response as _Response
        import json as _json
        return _Response(
            content=_json.dumps(
                {"code": -1, "message": "出于账号安全，本站不代理教务的登录/改密/登出操作；"
                                        "课表数据无需在页面内登录，绑定教务系统后自动读取"},
                ensure_ascii=False).encode("utf-8"),
            media_type="application/json",
        )
    return await call_next(request)


@app.middleware("http")
async def web_no_cache(request: Request, call_next):
    """开发期间给 /web 下的页面与脚本禁用浏览器缓存，
    避免改了 JS 后浏览器仍执行旧版本造成"页面还是老样子"。"""
    response = await call_next(request)
    if request.url.path.startswith("/web"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    """隐藏校验错误中的原始输入，避免把密码等字段回显给客户端。"""
    errors = [
        {key: value for key, value in error.items() if key not in {"input", "url"}}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": jsonable_encoder(errors)},
    )


def _user_out(row: sqlite3.Row) -> UserOut:
    return UserOut(
        id=row["id"],
        username=row["username"],
        email=row["email"],
        created_at=row["created_at"],
    )


def _auth_response(row: sqlite3.Row) -> AuthResponse:
    token, expires_in = create_access_token(row["id"])
    return AuthResponse(
        access_token=token,
        expires_in=expires_in,
        user=_user_out(row),
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> sqlite3.Row:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="登录状态无效或已过期，请重新登录",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized

    user_id = decode_access_token(credentials.credentials)
    if user_id is None:
        raise unauthorized

    user = database.get_user_by_id(user_id)
    if user is None:
        raise unauthorized
    return user


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    """API 根路径：返回文档、OpenAPI 描述和健康检查入口。"""
    return {
        "name": settings.app_name,
        "version": "1.0.0",
        "docs": "/docs",
        "redoc": "/redoc",
        "openapi": "/openapi.json",
        "health": "/api/health",
        "test": "/test",
    }


@app.get("/test", include_in_schema=False)
@app.get("/test/", include_in_schema=False)
def api_test_page() -> FileResponse:
    """API 测试页（只用于调试接口），修改 web/test.html 后刷新即可。"""
    return FileResponse(
        WEB_DIR / "test.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health", tags=["系统"], summary="健康检查")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/api/auth/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["认证"],
    summary="注册新用户",
    dependencies=[Depends(rate_limit)],
)
def register(payload: RegisterRequest) -> AuthResponse:
    email = str(payload.email).strip().lower()
    username = payload.username

    if database.username_exists(username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="该用户名已被使用"
        )
    if database.email_exists(email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="该邮箱已被注册"
        )

    user = database.create_user(username, email, hash_password(payload.password))
    if user is None:
        # 并发注册时由唯一索引兜底。
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="用户名或邮箱已被注册"
        )
    return _auth_response(user)


@app.post(
    "/api/auth/login",
    response_model=AuthResponse,
    tags=["认证"],
    summary="登录",
    dependencies=[Depends(rate_limit)],
)
def login(payload: LoginRequest) -> AuthResponse:
    account = payload.account.strip()
    if "@" in account:
        try:
            account = str(email_adapter.validate_python(account)).lower()
        except ValidationError:
            account = ""
    user = database.get_user_by_account(account) if account else None

    if user is None:
        # 保持与“密码错误”相近的耗时，降低账号枚举风险。
        verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="邮箱/用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="邮箱/用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return _auth_response(user)


@app.get(
    "/api/auth/me",
    response_model=UserOut,
    tags=["认证"],
    summary="获取当前登录用户",
)
def me(current_user: sqlite3.Row = Depends(get_current_user)) -> UserOut:
    return _user_out(current_user)


# 教务系统 / 课表接口（/api/jwc/*）。放在文件末尾导入，
# 因为 jwc_routes 需要复用上面的 get_current_user。
from .jwc_routes import router as jwc_router  # noqa: E402

app.include_router(jwc_router)
