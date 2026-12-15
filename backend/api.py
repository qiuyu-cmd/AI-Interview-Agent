"""Browser-facing API for the local interview application."""

import uuid
from pydantic import BaseModel, ConfigDict, StrictBool
from security.policy import disabled
from security import policy
from tools.executor import invoke
from . import recruiting
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from database import store
from .settings import ROOT, MODEL, KEY, config
from . import auth, service, rooms
from .schemas import Setup, Submit
from tools.registry import REGISTRY, TOOLS

app = FastAPI(title="回声面试")
app.include_router(recruiting.router)


@app.middleware("http")
async def browser(request: Request, call_next):
    if request.method == "POST" and request.headers.get("origin") not in (
        None,
        "http://127.0.0.1:8765",
        "http://localhost:8765",
        "http://127.0.0.1:5173",
    ):
        return Response(status_code=403)
    try:
        auth.identify(request)
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    path = request.url.path
    role = request.state.role
    permission = {
        "candidate": "interview.take",
        "hr": "hiring.manage",
    }[role]
    if path == "/api/hr/access":
        permission = "policy.manage"
    elif path.startswith("/api/hr/") or (
        path == "/api/interviews" and request.method == "POST"
    ):
        permission = "hiring.manage"
    elif path.endswith("/traces"):
        permission = "audit.read"
    elif path.endswith("/export"):
        permission = "report.export"
    elif path.endswith(("/start", "/voice", "/answer", "/end")):
        permission = "interview.take"
    if (
        path.startswith("/api/")
        and path != "/api/session"
        and (path != "/api/status" or role == "hr")
    ):
        from fastapi.concurrency import run_in_threadpool

        verdict = await run_in_threadpool(
            policy.api_check,
            request.state.user,
            role,
            request.state.expires_at,
            permission,
        )
        if verdict["decision"] != "allow":
            return JSONResponse(
                {
                    "detail": "授权服务不可用"
                    if verdict["reason"] == "pdp_unavailable"
                    else "当前身份无权操作"
                },
                status_code=503 if verdict["reason"] == "pdp_unavailable" else 403,
            )
    token = policy.principal.set(
        dict(
            user=request.state.user,
            role=role,
            owner=request.state.owner,
            workspace=auth.workspace_for(request.state.space),
            expires_at=request.state.expires_at,
            permission=permission,
        )
    )
    try:
        response = await call_next(request)
    finally:
        policy.principal.reset(token)
    if request.url.path == "/" or request.url.path.startswith("/api"):
        auth.attach(request, response)
        response.headers["cache-control"] = "no-store"
    return response


@app.get("/api/session")
def profile(request: Request):
    return auth.profile(request)


@app.post("/api/session")
def switch(body: auth.Login, request: Request):
    auth.select_user(request, body.user_id)
    return auth.profile(request)


@app.get("/api/status")
def health(request: Request):
    is_hr = request.state.role == "hr"
    blocked = (
        {a: disabled(auth.workspace_for(request.state.space), a) for a in TOOLS}
        if is_hr
        else {}
    )
    return dict(
        ready=True,
        pdp=policy.ready(),
        model=MODEL,
        configured=bool(KEY),
        default_mode=config.get("INTERVIEW_MODE", "live") if KEY else "local",
        tools={
            k: dict(
                scope=v[0],
                blocked=[a for a in blocked if k in blocked[a]],
                side_effect=v[1],
                resource_type="interview",
                agents=sorted(actor for actor, t in TOOLS.items() if k in t),
            )
            for k, v in REGISTRY.items()
            if is_hr
        },
    )


class Access(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: str
    tool: str
    enabled: StrictBool


@app.post("/api/hr/access", dependencies=[Depends(recruiting.hr)])
def access(body: Access, request: Request):
    if (
        body.tool not in TOOLS.get(body.actor, set())
        or REGISTRY[body.tool][1] != "none"
    ):
        raise HTTPException(400, "仅可调整已有的模型只读工具权限")
    attrs = dict(
        workspace=auth.workspace_for(request.state.space),
        actor=body.actor,
        tool=body.tool,
    )
    with store.engine.begin() as db:
        if body.enabled:
            db.execute(store.delete(store.ModelAccess).filter_by(**attrs))
        else:
            db.execute(
                store.insert(store.ModelAccess).values(**attrs).on_conflict_do_nothing()
            )
    return health(request)


def owners(request):
    space = request.state.space
    people = recruiting.candidates(space)
    return {
        auth.owner_for(space, u): (u, n)
        for u, n in people.items()
        if request.state.role == "hr" or u == request.state.user
    }


def scoped(sid, request):
    table = store.Interview
    with store.engine.connect() as db:
        s = db.scalar(
            store.select(table.state).where(
                table.id == sid, table.owner.in_(list(owners(request)))
            )
        )
    if not s:
        raise HTTPException(404, "找不到本场面试")
    return s


def get(sid, request):
    auth.candidate(request)
    s = store.load(sid, request.state.owner)
    if not s:
        raise HTTPException(404, "找不到本场面试")
    return s


async def process(task):
    try:
        return service.public(await task)
    except store.Conflict as exc:
        raise HTTPException(409, str(exc))
    except PermissionError:
        raise HTTPException(403, "工具调用不在当前角色权限内")
    except Exception as exc:
        print("Workflow error:", type(exc).__name__, flush=True)
        raise HTTPException(502, "面试处理未完成，请重试，或检查模型配置。") from None


@app.get("/api/interviews")
def history(request: Request):
    people = owners(request)
    table = store.Interview
    rows = []
    with store.engine.connect() as db:
        for s in db.scalars(
            store.select(table.state)
            .where(table.owner.in_(list(people)))
            .order_by(table.created.desc())
        ):
            uid, name = people[s["owner"]]
            row = dict(
                id=s["id"],
                user_id=uid,
                candidate_name=name,
                status=s["status"],
                created=s["created"],
                deadline=s.get("deadline"),
                count=len(s["answers"]),
                total=s["setup"]["count"],
                **{
                    k: s["setup"].get(k)
                    for k in ("position", "mode", "scheduled_at", "duration")
                },
            )
            if request.state.role == "hr":
                row.update(
                    resume_version=s.get("resume_version"),
                    score=(s.get("report") or {}).get("score"),
                )
            rows.append(row)
    return rows


@app.post("/api/interviews", dependencies=[Depends(recruiting.hr)])
def create(body: Setup, request: Request):
    return recruiting.publish(body, request)


@app.post("/api/interviews/{sid}/start")
async def start(sid: str, request: Request):
    get(sid, request)
    if (await request.body()).strip() not in (b"", b"{}"):
        raise HTTPException(422, "开始时不能修改面试设置")
    return await process(service.start(sid, request.state.owner))


@app.get("/api/interviews/{sid}")
def fetch(sid: str, request: Request):
    if request.state.role == "hr":
        s = scoped(sid, request)
        result = {
            k: s[k]
            for k in (
                "id",
                "created",
                "task_id",
                "user_id",
                "candidate_name",
                "resume_version",
                "resume_filename",
                "started_at",
                "deadline",
                "status",
            )
            if k in s
        }
        result["setup"] = {k: v for k, v in s["setup"].items() if k != "resume"}
        if s["status"] == "done":
            result.update(report=s["report"], answers=s["answers"])
        return result
    return service.public(get(sid, request))


@app.get("/api/interviews/{sid}/traces", dependencies=[Depends(recruiting.hr)])
def traces(sid: str, request: Request):
    scoped(sid, request)
    return [
        row
        | {
            "scope": REGISTRY[row["operation"]][0]
            if row["kind"] == "tool" and row["operation"] in REGISTRY
            else None,
            "session_id": sid,
            "agent_id": row["actor"],
        }
        for row in store.traces(sid)
    ]


async def advance(sid, request, answer=None):
    auth.candidate(request)
    get(sid, request)
    return await process(service.advance(sid, request.state.owner, answer))


@app.post("/api/interviews/{sid}/answer")
async def answer(sid: str, body: Submit, request: Request):
    return await advance(sid, request, body)


@app.post("/api/interviews/{sid}/end")
async def end(sid: str, request: Request):
    return await advance(sid, request)


@app.post("/api/interviews/{sid}/export", dependencies=[Depends(recruiting.hr)])
async def download(sid: str, request: Request):
    s = scoped(sid, request)
    if s["status"] != "done":
        raise HTTPException(409, "面试尚未结束")
    if s.get("workspace") != policy.principal.get()["workspace"]:
        raise HTTPException(403, "任务没有有效的工作区绑定")
    state = s | dict(initiator=request.state.user, trace_id=uuid.uuid4().hex)
    try:
        with policy.execution(state, "export"), policy.acting(state, "session_service"):
            data = await invoke(state, "session_service", "export_report")
    except PermissionError as exc:
        if str(exc) == "pdp_unavailable":
            raise HTTPException(503, "授权服务不可用") from exc
        raise HTTPException(403, "当前无权下载该报告，请刷新后重试") from exc
    return Response(
        data,
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=interview.json"},
    )


@app.post("/api/interviews/{sid}/voice")
async def join(sid: str, request: Request):
    s = get(sid, request)
    if s["status"] != "active" or service.expired(s):
        raise HTTPException(409, "面试已结束")
    try:
        return await rooms.dispatch(sid, request.state.expires_at)
    except Exception as e:
        print("dispatch failed", type(e).__name__)
        raise HTTPException(503, "语音调度失败，请检查 LiveKit 服务") from None


if (ROOT / "frontend/dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True), name="ui")
