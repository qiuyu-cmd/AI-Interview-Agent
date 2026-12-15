"""本地模拟账号体系。每个浏览器拥有独立的演示工作区。

身份来源优先级：JWT cookie > 浏览器指纹 cookie > 默认演示账号。
"""

import hashlib
import re
import secrets
import time

import jwt
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from .settings import LOCAL

# 内置演示账号 {user_id: (显示名, 角色)}。
ACCOUNTS = {
    "alice": ("小王", "candidate"),
    "bob": ("小李", "candidate"),
    "hr": ("招聘人员", "hr"),
}

COOKIE = "interview_session"
BROWSER_COOKIE = "interview_browser"

SESSION_TTL_SECONDS = 86_400 * 30  # 会话有效期：30 天
SPACE_PATTERN = re.compile(r"[a-f0-9]{48}")  # 合法的工作区指纹格式


def _signing_key():
    """读取或首次生成本地 JWT 签名密钥。"""
    path = LOCAL / "jwt.secret"
    if not path.exists():
        try:
            with path.open("x", encoding="ascii") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass  # 并发创建时以先落盘者为准
    return path.read_text(encoding="ascii").strip()


SIGNING_KEY = _signing_key()


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str


def owner_for(space, user):
    """派生数据归属键。alice 直接使用空间名（兼容历史数据）。"""
    if user == "alice":
        return space
    return hashlib.sha256(f"{space}:{user}".encode()).hexdigest()


def workspace_for(space):
    """工作区命名空间；保持与持久化数据一致的旧命名。"""
    return owner_for(space, "admin")


def accounts(space):
    """内置账号 + 该空间下动态创建的候选人账号。"""
    from database.store import Person, Session, engine, select  # 延迟导入避免循环依赖

    with Session(engine) as db:
        dynamic = {
            p.id: (p.name, "candidate")
            for p in db.scalars(select(Person).where(Person.space == space))
        }
        return ACCOUNTS | dynamic


def select_user(request, user):
    """把请求身份切换到指定账号；未知账号拒绝。"""
    options = ACCOUNTS if user in ACCOUNTS else accounts(request.state.space)
    if user not in options:
        raise HTTPException(400, "请选择演示账号")
    state = request.state
    state.user = user
    state.owner = owner_for(state.space, user)
    state.role = options[user][1]
    state.renew = True


def identify(request):
    """解析请求身份：优先 JWT，其次浏览器指纹，最后落到默认账号。"""
    state = request.state
    fresh_expiry = (int(time.time()) + SESSION_TTL_SECONDS) * 1000
    state.expires_at = fresh_expiry
    cookie = request.cookies.get(COOKIE)
    if cookie:
        try:
            claims = jwt.decode(
                cookie,
                SIGNING_KEY,
                algorithms=["HS256"],
                audience="interview",
                issuer="local-demo",
                options={"require": ["iat", "exp", "sub", "space"]},
            )
            state.space = claims["space"]
            state.expires_at = claims["exp"] * 1000
            if claims["sub"] in ("admin", "hr_peer"):
                # 已退役的管理会话：同工作区内降级为候选人会话。
                state.expires_at = fresh_expiry
                select_user(request, "alice")
                return
            select_user(request, claims["sub"])
            state.renew = False  # 有效会话不重发 cookie
            return
        except jwt.InvalidTokenError:
            # API 路径上的无效 token 直接 401；页面路径则静默重建身份。
            if request.url.path.startswith("/api/") and request.url.path != "/api/session":
                raise HTTPException(401, "会话失效，请刷新页面")
    previous = request.cookies.get(BROWSER_COOKIE, "")
    state.space = (
        previous if SPACE_PATTERN.fullmatch(previous) else secrets.token_hex(24)
    )
    select_user(request, "alice" if previous else "hr")


def attach(request, response):
    """需要续期时下发新的会话 cookie，并清理旧的浏览器指纹 cookie。"""
    if not request.state.renew:
        return
    now = int(time.time())
    claims = dict(
        sub=request.state.user,
        space=request.state.space,
        iat=now,
        exp=now + SESSION_TTL_SECONDS,
        iss="local-demo",
        aud="interview",
    )
    response.set_cookie(
        COOKIE,
        jwt.encode(claims, SIGNING_KEY, algorithm="HS256"),
        httponly=True,
        samesite="strict",
        max_age=SESSION_TTL_SECONDS,
    )
    if request.cookies.get(BROWSER_COOKIE):
        response.delete_cookie(BROWSER_COOKIE)


def candidate(request):
    """要求当前身份是候选人，否则 403。"""
    if request.state.role != "candidate":
        raise HTTPException(403, "请切换至候选人进行面试")


def profile(request):
    """当前身份与可选账号列表。"""
    return dict(
        user_id=request.state.user,
        role=request.state.role,
        accounts=[
            dict(id=uid, name=name, role=role)
            for uid, (name, role) in accounts(request.state.space).items()
        ],
    )
