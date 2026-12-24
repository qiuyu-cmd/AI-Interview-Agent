"""工具入口和执行前的通用检查。业务参数及字段限制由具体应用补充。"""

from security import scope_token


def check_call(call):
    """模型不能用工具参数覆盖来自可信工作流的业务参数。"""
    if call.get("args") != {} or not call.get("id"):
        raise ValueError("unexpected_tool_arguments")


def check_access(spec, assignments, actor, name, source):
    """即使策略误放行，仍要求能力启用且调用来源已获授权。"""
    if not spec.enabled:
        raise PermissionError("tool_disabled")
    if name not in assignments.get(source, {}).get(actor, ()):
        raise PermissionError("tool_not_available")


def verify_token(outcome, name, actor, scope):
    """验证短期调用凭证及目标工具、执行身份和授权范围。"""
    token = outcome.get("scope_token")
    claim = scope_token.verify(token) if token else None
    if claim is None:
        raise PermissionError("scope_token_invalid")
    if claim.get("tool") != name:
        raise PermissionError("scope_token_tool_mismatch")
    if claim.get("actor") != actor:
        raise PermissionError("scope_token_actor_mismatch")
    if claim.get("scope") != scope:
        raise PermissionError("scope_token_scope_mismatch")
    return claim


def check_binding(claim, state, context, source):
    """从执行上下文重新构造凭证应绑定的字段，逐项比较值和类型。"""
    for key, expected in scope_token.binding(state, context, source).items():
        if type(claim.get(key)) is not type(expected) or claim[key] != expected:
            raise PermissionError(f"scope_token_{key}_mismatch")
