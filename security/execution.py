"""工具和后端业务函数共享的授权、凭证、结果检查及审计。"""

import copy
import time
import uuid
from contextlib import contextmanager

from database.store import log
from security import pep
from security import policy
from security import post_exec
from security import scope_token
from security.catalog import PERMISSIONS
from security.interview import calls
from security.interview.permissions import BUSINESS_ACCESS
from security.model_inputs import check_read
from security.post_exec import PostExecViolation
from security.resources import SideEffect

MAX_TOOL_NAME_LOGGED = 100


def read_access(actor: str, state: dict, assignments: dict) -> set[str]:
    """对来源白名单、任务授权和工作区限制取交集。"""
    if policy.node.get():
        state, context = policy.resolve(state, actor)
        grants = context["grants"]
    else:
        # 管理端预览不产生执行授权，执行时仍需绑定真实节点。
        grants = {spec.scope for spec in PERMISSIONS.values() if spec.enabled}
    blocked = policy.disabled(state.get("workspace"), actor)
    return {
        name
        for name in assignments.get(actor, ())
        if name not in blocked
        and PERMISSIONS[name].side_effect is SideEffect.NONE
        and PERMISSIONS[name].scope in grants
    }


def _self_check(outcome, name, actor, payload, state, source):
    """重新核对当前调用与凭证的绑定，再校验业务范围。"""
    claim = pep.verify_token(outcome, name, actor, PERMISSIONS[name].scope)
    calls.check_note_binding(policy, name, state, payload, claim)
    _, context = policy.resolve(state, actor)
    pep.check_binding(claim, state, context, source)
    calls.check_fields(name, payload, claim, outcome)


def enforce(before, after, name, payload, outcome):
    """按已注册的能力执行结果核验。"""
    post_exec.enforce(before, after, PERMISSIONS[name], payload, outcome)


def run(state, actor, name, source, payload, outcome, handler):
    """授权后的执行段：二次授权、字段收窄、token 自验、POST-EXEC 核对。"""
    try:
        current = calls.authorize(policy, state, actor, name, source, payload)
    except PermissionError:
        outcome.update(policy.latest.get() or {})
        raise
    payload = calls.narrow(name, payload, outcome, current)
    _self_check(outcome, name, actor, payload, state, source)
    spec = PERMISSIONS[name]
    before = post_exec.snapshot(state)
    try:
        # 处理器只能拿到副本，避免篡改用于核对的原始参数。
        result = handler(state, copy.deepcopy(payload))
        enforce(before, state, name, payload, outcome)
        if spec.validate_result is not None:
            if spec.validate_result(before, result) is not True:
                raise PermissionError("invalid_export_result")
    except PostExecViolation:
        raise
    except Exception:
        post_exec.rollback(state, before)
        outcome.update(decision="deny", reason=calls.failure_reason(name))
        raise
    if spec.side_effect is SideEffect.NONE:
        active = policy.node.get()
        context = active[1].get("model_input") if active else None
        check_read(state, actor, name, outcome, result, context)
    elif spec.validate_result is None and result is not None:
        # 写操作没有读取权限，不能把写入结果当作读取内部状态的旁路。
        post_exec.rollback(state, before)
        raise PermissionError("unexpected_write_result")
    return result


@contextmanager
def audit(state, actor, name, source, kind):
    """绑定独立调用 ID，正常、拒绝和异常都写审计。"""
    start = time.perf_counter()
    status = "error"
    outcome = {}
    invocation = scope_token.invocation_id.set(uuid.uuid4().hex)
    decision_token = policy.latest.set(None)
    try:
        yield outcome
        status = "ok"
    except PermissionError as exc:
        if not outcome:
            outcome.update(policy.latest.get() or {})
        if outcome.get("decision") != "deny":
            outcome.update(decision="deny", reason=str(exc))
        raise
    finally:
        if not outcome:
            # 授权前就失败的调用也要留下拒绝记录。
            outcome.update(
                policy.latest.get() or dict(decision="deny", reason="invalid_call")
            )
        scope_token.invocation_id.reset(invocation)
        policy.latest.reset(decision_token)
        # 参数校验可能在视图解析前就失败，审计仍绑定真实场次，不能采信自报 ID。
        active = policy.node.get()
        audit_state = active[0] if active else state
        log(
            audit_state,
            kind,
            actor,
            name[:MAX_TOOL_NAME_LOGGED],
            status,
            start,
            source,
            outcome,
        )


def business(view, actor, name, function, payload=None):
    """仅执行调用点指定的后端函数。业务路径没有工具请求和模型来源。"""
    with audit(view, actor, name, "workflow", "operation") as outcome:
        state, _ = policy.resolve(view, actor)
        if name not in BUSINESS_ACCESS.get(actor, ()) or not PERMISSIONS[name].enabled:
            raise PermissionError("operation_not_available")
        outcome.update(policy.authorize(state, actor, name, "workflow"))
        return run(state, actor, name, "workflow", payload, outcome, function)
