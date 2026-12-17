"""浏览器端 API：面试会话、候选人管理、审计查询与报告导出的 HTTP 入口。

中间件承担三层职责：来源校验（防跨站）、身份识别、按路径映射权限并调用 PDP。
"""

import uuid

from fastapi import Depends
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import StrictBool

from backend import auth
from backend import phases
from backend import recruiting
from backend import rooms
from backend import service
from backend.operations import OPERATIONS
from backend.schemas import Setup
from backend.schemas import Submit
from backend.settings import KEY
from backend.settings import MODEL
from backend.settings import ROOT
from backend.settings import config
from database import store
from security import policy
from security.policy import disabled
from security.catalog import CAPABILITIES
from security.catalog import GRANTS
from security.resources import SideEffect
from tools.executor import invoke
from tools.registry import LEGACY_PLAN_READ
from tools.registry import PLAN_STATE
from tools.registry import REGISTRY
from tools.registry import TOOLS

# 允许发起 POST 的前端来源；其余一律 403（简单 CSRF 防线）。
ALLOWED_ORIGINS = (
    None,
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://127.0.0.1:5173",
)

# 角色到默认权限的映射；个别路径会在中间件里覆写。
ROLE_PERMISSIONS = {
    "candidate": "interview.take",
    "hr": "hiring.manage",
}

# 不需要 PDP 决策的公开路径。
PUBLIC_PATHS = ("/api/session",)
ACCESS_FIELDS = ("scope", "resource_type", "enabled")

app = FastAPI(title="回声面试")
app.include_router(recruiting.router)


def _permission_for(path, method, role):
    """按请求路径与角色推导所需的 OPA 权限。"""
    if path == "/api/hr/access":
        return "policy.manage"
    if path.startswith("/api/hr/") or (path == "/api/interviews" and method == "POST"):
        return "hiring.manage"
    if path.endswith("/traces"):
        return "audit.read"
    if path.endswith("/export"):
        return "report.export"
    if path.endswith(("/start", "/voice", "/answer", "/end")):
        return "interview.take"
    return ROLE_PERMISSIONS[role]


@app.middleware("http")
async def browser(request: Request, call_next):
    """来源校验 → 身份识别 → 权限决策 → 注入 principal 上下文。"""
    if (
        request.method == "POST"
        and request.headers.get("origin") not in ALLOWED_ORIGINS
    ):
        return Response(status_code=403)
    try:
        auth.identify(request)
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    path = request.url.path
    role = request.state.role
    permission = _permission_for(path, request.method, role)

    # 除公开路径与候选人状态页外，所有 API 都过 PDP。
    is_public = path in PUBLIC_PATHS or (path == "/api/status" and role != "hr")
    if path.startswith("/api/") and not is_public:
        from fastapi.concurrency import run_in_threadpool  # 避免循环依赖

        verdict = await run_in_threadpool(
            policy.api_check,
            request.state.user,
            role,
            request.state.expires_at,
            permission,
        )
        if verdict["decision"] != "allow":
            is_pdp_down = verdict["reason"] == "pdp_unavailable"
            return JSONResponse(
                {"detail": "授权服务不可用" if is_pdp_down else "当前身份无权操作"},
                status_code=503 if is_pdp_down else 403,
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
    """查询当前模拟身份及可切换账号。"""
    return auth.profile(request)


@app.post("/api/session")
def switch(body: auth.Login, request: Request):
    """切换模拟身份并返回会话资料。"""
    auth.select_user(request, body.user_id)
    return auth.profile(request)


def _access_entries(entries: dict, blocked: dict) -> dict:
    """展示权限归属，不能将后端操作混入模型工具目录。"""
    result = {}
    for name, spec in entries.items():
        entry = {field: getattr(spec, field) for field in ACCESS_FIELDS}
        entry.update(
            resource=spec.resource_type,  # 兼容旧版状态接口。
            resource_scope=spec.resource.pattern,
            side_effect=spec.side_effect.value,
            blocked=sorted(actor for actor, names in blocked.items() if name in names),
            agents=sorted(actor for actor, names in GRANTS.items() if name in names),
        )
        entry["model_agents"] = sorted(
            actor for actor, names in TOOLS.items() if name in names
        )
        result[name] = entry
    return result


@app.get("/api/status")
def health(request: Request):
    """仅 HR 可以查看模型工具和独立的内部操作权限。"""
    is_hr = request.state.role == "hr"
    blocked = {}
    if is_hr:
        workspace = auth.workspace_for(request.state.space)
        blocked = {actor: disabled(workspace, actor) for actor in GRANTS}
    status = dict(
        ready=True,
        pdp=policy.ready(),
        model=MODEL,
        configured=bool(KEY),
        default_mode=config.get("INTERVIEW_MODE", "live") if KEY else "local",
    )
    status["tools"] = _access_entries(REGISTRY, blocked) if is_hr else {}
    status["operations"] = _access_entries(OPERATIONS, blocked) if is_hr else {}
    return status


class Access(BaseModel):
    """HR 对工作区内一项只读权限的调整。"""

    model_config = ConfigDict(extra="forbid")
    actor: str
    tool: str
    enabled: StrictBool


@app.post("/api/hr/access", dependencies=[Depends(recruiting.hr)])
def access(body: Access, request: Request):
    """HR 只能调整已分配的只读工具和内部读取权限。"""
    spec = CAPABILITIES.get(body.tool)
    is_readonly_tool = (
        spec is not None and spec.enabled and spec.side_effect is SideEffect.NONE
    )
    if body.tool not in GRANTS.get(body.actor, set()) or not is_readonly_tool:
        raise HTTPException(400, "仅可调整已启用且分配给该角色的只读权限")
    attrs = dict(
        workspace=auth.workspace_for(request.state.space),
        actor=body.actor,
        tool=body.tool,
    )
    with store.engine.begin() as db:
        if body.enabled:
            db.execute(store.delete(store.ModelAccess).filter_by(**attrs))
            if body.tool == PLAN_STATE:
                # 只在 HR 明确开启时解除同一身份、同一工作区的旧禁用记录。
                attrs["tool"] = LEGACY_PLAN_READ
                db.execute(store.delete(store.ModelAccess).filter_by(**attrs))
        else:
            db.execute(
                store.insert(store.ModelAccess).values(**attrs).on_conflict_do_nothing()
            )
    return health(request)


def owners(request):
    """当前请求可见的候选人 {owner: (user_id, name)}。HR 看全部，候选人只看自己。"""
    space = request.state.space
    people = recruiting.candidates(space)
    is_hr = request.state.role == "hr"
    return {
        auth.owner_for(space, uid): (uid, name)
        for uid, name in people.items()
        if is_hr or uid == request.state.user
    }


def scoped(sid, request):
    """按请求者可见范围加载面试状态；不可见即 404。"""
    table = store.Interview
    with store.engine.connect() as db:
        state = db.scalar(
            store.select(table.state).where(
                table.id == sid, table.owner.in_(list(owners(request)))
            )
        )
    if not state:
        raise HTTPException(404, "找不到本场面试")
    return state


def get(sid, request):
    """候选人视角加载自己的面试状态。"""
    auth.candidate(request)
    state = store.load(sid, request.state.owner)
    if not state:
        raise HTTPException(404, "找不到本场面试")
    return state


async def process(task):
    """统一的工作流执行包装：把各类异常映射为合适的 HTTP 状态码。"""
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
    """当前请求者可见的面试列表。HR 额外看到简历版本与分数。"""
    people = owners(request)
    table = store.Interview
    rows = []
    with store.engine.connect() as db:
        for state in db.scalars(
            store.select(table.state)
            .where(table.owner.in_(list(people)))
            .order_by(table.created.desc())
        ):
            uid, name = people[state["owner"]]
            row = dict(
                id=state["id"],
                user_id=uid,
                candidate_name=name,
                status=state["status"],
                created=state["created"],
                deadline=state.get("deadline"),
                count=len(state["answers"]),
                total=state["setup"]["count"],
                **{
                    k: state["setup"].get(k)
                    for k in ("position", "mode", "scheduled_at", "duration")
                },
            )
            if state.get("phase"):
                row["phase"] = phases.progress(state)
            if request.state.role == "hr":
                row.update(
                    resume_version=state.get("resume_version"),
                    score=(state.get("report") or {}).get("score"),
                )
            rows.append(row)
    return rows


@app.post("/api/interviews", dependencies=[Depends(recruiting.hr)])
def create(body: Setup, request: Request):
    """由 HR 创建带有固定任务权限的面试。"""
    return recruiting.publish(body, request)


@app.post("/api/interviews/{sid}/start")
async def start(sid: str, request: Request):
    """按会话身份启动候选人面试。"""
    get(sid, request)
    if (await request.body()).strip() not in (b"", b"{}"):
        raise HTTPException(422, "开始时不能修改面试设置")
    return await process(service.start(sid, request.state.owner))


# HR 查看面试详情时返回的字段；简历原文永不出现在此。
HR_INTERVIEW_FIELDS = (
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


@app.get("/api/interviews/{sid}")
def fetch(sid: str, request: Request):
    """按角色投影面试详情。"""
    if request.state.role == "hr":
        state = scoped(sid, request)
        result = {k: state[k] for k in HR_INTERVIEW_FIELDS if k in state}
        # setup 里剔除简历原文，HR 只见元信息。
        result["setup"] = {k: v for k, v in state["setup"].items() if k != "resume"}
        if state.get("phase"):
            result["phase"] = phases.progress(state)
            result["phase_history"] = state["phase_history"]
        if state["status"] == "done":
            result.update(report=state["report"], answers=state["answers"])
        return result
    return service.public(get(sid, request))


@app.get("/api/interviews/{sid}/traces", dependencies=[Depends(recruiting.hr)])
def traces(sid: str, request: Request):
    """审计轨迹查询。工具类记录补充其 scope 与代理标识。"""
    scoped(sid, request)
    return [
        row
        | {
            "scope": (
                CAPABILITIES[row["operation"]].scope
                if row["operation"] in CAPABILITIES
                else None
            ),
            "session_id": sid,
            "agent_id": row["actor"],
        }
        for row in store.traces(sid)
    ]


async def advance(sid, request, answer=None):
    """答题或结束的公共推进逻辑。"""
    auth.candidate(request)
    get(sid, request)
    return await process(service.advance(sid, request.state.owner, answer))


@app.post("/api/interviews/{sid}/answer")
async def answer(sid: str, body: Submit, request: Request):
    """提交本轮回答。"""
    return await advance(sid, request, body)


@app.post("/api/interviews/{sid}/end")
async def end(sid: str, request: Request):
    """结束当前候选人的面试。"""
    return await advance(sid, request)


@app.post("/api/interviews/{sid}/export", dependencies=[Depends(recruiting.hr)])
async def download(sid: str, request: Request):
    """导出面试报告。走完整的 export 授权链：执行上下文 + 工具授权。"""
    state = scoped(sid, request)
    if state["status"] != "done":
        raise HTTPException(409, "面试尚未结束")
    if state.get("workspace") != policy.principal.get()["workspace"]:
        raise HTTPException(403, "任务没有有效的工作区绑定")
    export_state = state | dict(initiator=request.state.user, trace_id=uuid.uuid4().hex)
    try:
        with policy.execution(export_state, "export"), policy.acting(
            export_state, "session_service"
        ):
            data = await invoke(export_state, "session_service", "export_report")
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
    """加入语音面试房间。"""
    state = get(sid, request)
    if state["status"] != "active" or service.expired(state):
        raise HTTPException(409, "面试已结束")
    try:
        return await rooms.dispatch(sid, request.state.expires_at)
    except Exception as exc:
        print("dispatch failed", type(exc).__name__)
        raise HTTPException(503, "语音调度失败，请检查 LiveKit 服务") from None


if (ROOT / "frontend/dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True), name="ui")
