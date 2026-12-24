"""面试授权入口。绑定任务与工作负载身份，组装事实并校验策略响应。

只有可信运行时代码能构造决策输入：会话身份来自认证中间件，
资源状态以数据库真身为准，调用方的视图仅用于绑定校验。
"""

import hashlib
import json
import time
from contextlib import contextmanager

from sqlalchemy import func

from backend import phases
from database import store
from security.catalog import PERMISSIONS
from security.catalog import GRANTS
from tools.registry import LEGACY_PLAN_READ
from tools.registry import PLAN_STATE
from tools.registry import RECORD_NOTE

from . import agent_identity
from . import pdp
from . import scope_token
from .context import latest
from .context import node
from .context import principal
from .fields import HISTORY
from .fields import valid_fields
from .fields import valid_history_grant
from .interview import facts

# 策略版本，必须与 interview.rego 顶部的 version 一致；不一致时拒绝采信 PDP 响应。
VERSION = "interview.v12"

PROBE_VALIDITY_MS = 60_000  # 就绪探针会话的有效期
FAILURE_WINDOW_MS = 60_000  # 拒绝计数的滑动窗口（与 rego 的 failure_budget 规则配套）

# 会话中传给 PDP 的字段子集；多一个字段都是信息泄露面。
SESSION_FIELDS = ("user", "role", "expires_at", "permission")

# 状态指纹覆盖的字段：任何一项变化都会使旧授权失效。
FINGERPRINT_FIELDS = (
    "id",
    "task_id",
    "user_id",
    "owner",
    "workspace",
    "resume_version",
    "setup",
    "grants",
)


def decide(payload):
    """在面试授权入口固定策略路径及版本。"""
    return pdp.decide(payload, path="interview/decision", version=VERSION)


def api_check(user, role, expiry, permission):
    """面向 HTTP API 的轻量决策：只校验会话与权限。"""
    return decide(
        {
            "kind": "api",
            "session": dict(
                user=user, role=role, expires_at=expiry, permission=permission
            ),
        }
    )


def ready():
    """探测 PDP 是否存活；存活返回策略版本，否则返回 None。"""
    probe = api_check(
        "probe",
        "candidate",
        int(time.time() * 1000) + PROBE_VALIDITY_MS,
        "interview.take",
    )
    return VERSION if probe["decision"] == "allow" else None


def disabled(workspace, actor):
    """返回该工作区下被 HR 手动禁用的工具名集合。"""
    if not workspace:
        return set()
    model = store.ModelAccess
    with store.engine.connect() as db:
        blocked = set(
            db.scalars(
                store.select(model.tool).where(
                    model.workspace == workspace, model.actor == actor
                )
            )
        )
    # 已禁用的旧计划读取在升级后继续生效。
    if LEGACY_PLAN_READ in blocked:
        blocked.add(PLAN_STATE)
    return blocked


def digest(data):
    """稳定序列化后取 SHA-256，用于状态指纹。"""
    canonical = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def task_scopes(state):
    """任务发布时冻结的能力清单。导出权限不在此列；HR 可关掉简历访问。"""
    scopes = {
        spec.scope
        for spec in PERMISSIONS.values()
        if spec.enabled and spec.scope != "report.export"
    }
    if not state["setup"].get("use_resume", True):
        scopes.discard("resume.read")
    if state["setup"].get("count", 0) < phases.MIN_TOPICS:
        scopes.discard("phase.advance")
    return sorted(scopes)


def fingerprint(state):
    """任务配置级指纹：发布参数或授权清单变化时，旧授权全部失效。"""
    return digest({k: state.get(k) for k in FINGERPRINT_FIELDS})


def report_version(state):
    """报告级指纹：在任务指纹之上叠加答案与报告内容，用于导出事件的绑定校验。"""
    return digest(
        [
            fingerprint(state),
            state.get("answers"),
            state.get("report"),
            state.get("candidate_name"),
        ]
    )


@contextmanager
def execution(state, event):
    """建立一次工作流执行的根上下文。导出事件只授予 report.export 一项权限。"""
    who = principal.get()
    if not who:
        raise PermissionError("missing_principal")
    is_exporting = event == "export"
    version = report_version(state) if is_exporting else fingerprint(state)
    original = state.get("initiator", state["user_id"])
    grants = (
        ["report.export"] if is_exporting else state.get("grants", task_scopes(state))
    )
    root = dict(
        user=original,
        interview_id=state["id"],
        task_id=state["task_id"],
        event=event,
        version=version,
        grants=grants,
        turn=len(state["answers"]),
        status=state["status"],
        actor="root",
    )
    root["agent_token"] = agent_identity.issue(
        dict(
            agent="root",
            parent="",
            session=root["interview_id"],
            user=original,
            task=root["task_id"],
            event=event,
            version=version,
            turn=root["turn"],
            grants=grants,
        ),
        ttl_ms=agent_identity.ROOT_TTL_MS,
    )
    token = node.set((state, root))
    try:
        yield root
    finally:
        node.reset(token)


@contextmanager
def acting(state, actor, *, submitted_at=None):
    """绑定一个代理节点的执行上下文。

    委托权限只能收窄不能放大：子节点的 grants = 根授权 ∩ 该角色的工具 scope。
    """
    _, root = node.get()
    history = state.setdefault("chain_history", [])
    # 父节点 = 同一 trace 内上一次执行的 actor；跨 trace 则回到 root。
    parent = (
        history[-1]["actor"]
        if history and history[-1]["trace"] == state["trace_id"]
        else "root"
    )
    role_scopes = {PERMISSIONS[n].scope for n in GRANTS[actor]}
    delegated = sorted(set(root["grants"]) & role_scopes)
    ctx = root | dict(
        actor=actor, parent=parent, grants=delegated, submitted_at=submitted_at
    )
    ctx["agent_token"] = agent_identity.derive(
        root["agent_token"], actor, parent=parent, grants=delegated
    )
    ctx["agent_claim"] = None
    token = node.set((state, ctx))
    try:
        yield ctx
        history.append(
            dict(
                actor=actor,
                parent=parent,
                trace=state["trace_id"],
                event=ctx["event"],
                grants=delegated,
                user=ctx["user"],
                task=ctx["task_id"],
                version=ctx["version"],
            )
        )
    finally:
        node.reset(token)


def resolve(view, actor):
    """确认调用方视图绑定在当前节点上下文上，防止跨会话/跨节点冒用。"""
    active = node.get()
    is_actor_match = active and active[1]["actor"] == actor
    is_state_match = active and view.get("id") == active[0]["id"]
    if not (is_actor_match and is_state_match):
        raise PermissionError("unbound_agent")
    ctx = active[1]
    claim = ctx.get("agent_claim")
    if claim is None:
        claim = agent_identity.verify(ctx.get("agent_token"))
        expected_claim = dict(
            agent=actor,
            parent=ctx["parent"],
            session=active[0]["id"],
            user=ctx["user"],
            task=ctx["task_id"],
            version=ctx["version"],
            turn=ctx["turn"],
            grants=sorted(ctx["grants"]),
        )
        if claim is None or any(
            claim.get(key) != value for key, value in expected_claim.items()
        ):
            raise PermissionError("agent_identity_denied")
        if not agent_identity.consume(claim):
            raise PermissionError("agent_identity_replayed")
        ctx["agent_claim"] = claim
    return active


def _recent_failures(interview_id):
    """近一个窗口内的拒绝次数，供 rego 的熔断规则使用。"""
    cutoff = int(time.time() * 1000) - FAILURE_WINDOW_MS
    with store.engine.connect() as db:
        return db.scalar(
            store.select(func.count())
            .select_from(store.Trace)
            .where(
                store.Trace.interview_id == interview_id,
                store.Trace.decision == "deny",
                store.Trace.at > cutoff,
            )
        )


def _is_bound(who, current, ctx, is_exporting, expected_version):
    """调用方视图与数据库真身的绑定校验。

    任何一项失配都说明调用方持有过期或被篡改的视图，整组拒绝。
    """
    workspace = current.get("workspace")
    has_workspace = bool(workspace)
    is_workspace_match = workspace == who["workspace"]
    # 导出事件允许 HR 跨 owner 操作；其余事件必须 owner 一致。
    is_owner_match = is_exporting or who["owner"] == current["owner"]
    is_status_match = current["status"] == ctx["status"]
    is_turn_match = len(current["answers"]) == ctx["turn"]
    caller_version = report_version(current) if is_exporting else fingerprint(current)
    is_view_match = caller_version == expected_version
    is_task_match = current.get("task_version", fingerprint(current)) == fingerprint(
        current
    )
    return all(
        (
            has_workspace,
            is_workspace_match,
            is_owner_match,
            is_status_match,
            is_turn_match,
            is_view_match,
            is_task_match,
        )
    )


def note_binding(state: dict, note: dict) -> str:
    """将签名凭证限定在一场面试的一轮和一份笔记，令牌不携带正文。"""
    return digest([state["id"], state["task_id"], len(state["answers"]), note])


def authorize(state, actor, name, source, note=None):
    """工具调用的授权主入口：组装五维策略输入，交给 PDP 决策。

    输入的全部字段都取自可信运行时（认证会话、注册表声明、数据库真身、
    委托链），调用方传入的 state 仅用于绑定校验，不直接采信其内容。
    """
    view_state, ctx = resolve(state, actor)
    who = principal.get()
    # 节点级校验：图引擎以 __node__ 名义请求，不经过具体工具。
    is_node_check = source == "runtime" and name == "__node__"
    if not who or (not is_node_check and name not in PERMISSIONS):
        raise PermissionError("unknown_principal_or_tool")
    if is_node_check:
        scope, effect = "node.execute", "none"
        resource_type = (
            "evaluation" if actor in {"supervisor", "interviewer"} else "interview"
        )
        is_reserved = False
    else:
        spec = PERMISSIONS[name]
        scope, effect = spec.scope, spec.side_effect.value
        resource_type = spec.resource_type
        is_reserved = not spec.enabled

    is_exporting = ctx["event"] == "export"
    table = store.Interview
    with store.engine.connect() as db:
        # 资源真身以 (id, owner) 双重定位回数据库查询，不信任调用方视图。
        current = db.scalar(
            store.select(table.state).where(
                table.id == view_state["id"], table.owner == view_state["owner"]
            )
        )
    if not current:
        raise PermissionError("resource_missing")
    failures = _recent_failures(view_state["id"])

    workspace = current.get("workspace")
    identity = current.get("user_id", "alice")
    expected_version = report_version(current) if is_exporting else fingerprint(current)
    is_bound = _is_bound(who, current, ctx, is_exporting, expected_version)

    blocked = disabled(workspace, actor)
    # 评分字段授权只对取分工具及 supervisor/interviewer 的节点校验生效。
    evaluation_access = name == "get_evaluations" or (
        is_node_check and actor in {"supervisor", "interviewer"}
    )

    environment = facts.environment(
        view_state, current, ctx, name, blocked, is_reserved, failures
    )
    if source == "model" and "model_action" in ctx:
        environment["model_action"] = ctx["model_action"]
    resource = dict(
        type=resource_type,
        id=view_state["id"],
        version=expected_version,
        status=current["status"],
        workspace=workspace,
        owner=identity,
        bound=is_bound,
        task_id=current.get("task_id"),
        grants=(
            ["report.export"]
            if is_exporting
            else current.get("grants", task_scopes(current))
        ),
    )
    chain = dict(
        task_id=ctx["task_id"],
        version=ctx["version"],
        actor=ctx["actor"],
        parent=ctx["parent"],
        grants=ctx["grants"],
        original_user=ctx["user"],
        event=ctx["event"],
    )
    agent_claim = ctx.get("agent_claim") or {}
    chain["agent_verified"] = agent_claim.get("agent") == actor
    chain["agent_id"] = agent_claim.get("agent")
    chain["agent_audience"] = agent_claim.get("aud")
    chain["agent_grants"] = agent_claim.get("grants", [])
    if name == RECORD_NOTE:
        chain["interview_id"] = ctx["interview_id"]
        if note is not None:
            resource["note"] = facts.note_resource(view_state, note)

    payload = dict(
        kind="node" if is_node_check else "tool",
        session={k: who[k] for k in SESSION_FIELDS},
        tool=dict(name=name, actor=actor, scope=scope, effect=effect, source=source),
        resource=resource,
        environment=environment,
        chain=chain,
    )
    outcome = decide(payload) | dict(
        parent=ctx["parent"], original_user=ctx["user"], version=expected_version
    )
    # 即使错误的策略返回 allow，也不能激活仍处于声明阶段的工具。
    if is_reserved and outcome["decision"] == "allow":
        outcome.update(decision="deny", reason="tool_disabled")
    # 字段授权只允许在已放行的决策上进一步收窄；非法字段清单直接改判拒绝。
    if name == HISTORY:
        if outcome["decision"] == "allow" and not valid_history_grant(actor, outcome):
            outcome.update(decision="deny", reason="invalid_field_grant")
        if outcome["decision"] != "allow":
            outcome.update(allowed_fields=[], history_limit=0)
    elif evaluation_access:
        if outcome["decision"] == "allow" and not valid_fields(
            name, outcome.get("allowed_fields")
        ):
            outcome.update(
                decision="deny", reason="invalid_field_grant", allowed_fields=[]
            )
        elif outcome["decision"] != "allow":
            outcome["allowed_fields"] = []
    else:
        outcome.pop("allowed_fields", None)
    # 只有实际工具调用需要短期凭证，签发失败直接拒绝并记录原因。
    if not is_node_check and outcome["decision"] == "allow":
        try:
            extra_claims = {}
            if name == RECORD_NOTE:
                if note is None:
                    raise PermissionError("missing_note")
                extra_claims["note_binding"] = note_binding(view_state, note)
            outcome["scope_token"] = scope_token.issue(
                dict(
                    **scope_token.binding(view_state, ctx, source),
                    actor=actor,
                    tool=name,
                    scope=scope,
                    allowed_fields=outcome.get("allowed_fields"),
                    history_limit=outcome.get("history_limit"),
                    **extra_claims,
                )
            )
        except RuntimeError:
            outcome.update(decision="deny", reason="scope_token_unavailable")
    latest.set(outcome)
    if outcome["decision"] != "allow":
        raise PermissionError(outcome["reason"])
    return outcome
