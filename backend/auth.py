"""Local simulated accounts. Each browser owns an isolated demo workspace."""

import re, secrets, time, hashlib, jwt
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from .settings import LOCAL

ACCOUNTS = {
    "alice": ("小王", "candidate"),
    "bob": ("小李", "candidate"),
    "hr": ("招聘人员", "hr"),
}
COOKIE = "interview_session"


def key():
    path = LOCAL / "jwt.secret"
    if not path.exists():
        try:
            with path.open("x", encoding="ascii") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    return path.read_text(encoding="ascii").strip()


SIGNING_KEY = key()


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str


def owner_for(space, user):
    if user == "alice":
        return space
    return hashlib.sha256(f"{space}:{user}".encode()).hexdigest()


def workspace_for(space):
    # Keep the existing workspace namespace for persisted interview data.
    return owner_for(space, "admin")


def accounts(space):
    from database.store import Person, Session, select, engine

    with Session(engine) as db:
        return ACCOUNTS | {
            p.id: (p.name, "candidate")
            for p in db.scalars(select(Person).where(Person.space == space))
        }


def select_user(request, user):
    options = ACCOUNTS if user in ACCOUNTS else accounts(request.state.space)
    if user not in options:
        raise HTTPException(400, "请选择演示账号")
    state = request.state
    state.user = user
    state.owner = owner_for(state.space, user)
    state.role = options[user][1]
    state.renew = True


def identify(request):
    state = request.state
    state.expires_at = (int(time.time()) + 86400 * 30) * 1000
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
                # Replace retired sessions in the same workspace with a candidate session.
                state.expires_at = (int(time.time()) + 86400 * 30) * 1000
                select_user(request, "alice")
                return
            select_user(request, claims["sub"])
            state.renew = False
            return
        except jwt.InvalidTokenError:
            if (
                request.url.path.startswith("/api/")
                and request.url.path != "/api/session"
            ):
                raise HTTPException(401, "会话失效，请刷新页面")
    previous = request.cookies.get("interview_browser", "")
    state.space = (
        previous if re.fullmatch("[a-f0-9]{48}", previous) else secrets.token_hex(24)
    )
    select_user(request, "alice" if previous else "hr")


def attach(request, response):
    if request.state.renew:
        now = int(time.time())
        claims = dict(
            sub=request.state.user,
            space=request.state.space,
            iat=now,
            exp=now + 86400 * 30,
            iss="local-demo",
            aud="interview",
        )
        response.set_cookie(
            COOKIE,
            jwt.encode(claims, SIGNING_KEY, algorithm="HS256"),
            httponly=True,
            samesite="strict",
            max_age=86400 * 30,
        )
        if request.cookies.get("interview_browser"):
            response.delete_cookie("interview_browser")


def candidate(request):
    if request.state.role != "candidate":
        raise HTTPException(403, "请切换至候选人进行面试")


def profile(request):
    return dict(
        user_id=request.state.user,
        role=request.state.role,
        accounts=[
            dict(id=k, name=v[0], role=v[1])
            for k, v in accounts(request.state.space).items()
        ],
    )
