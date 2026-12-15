"""所有工具调用的唯一执行入口（PEP）。

工作流内部调用与模型自主调用共用 dispatch 这一条管道：
入口校验 → 策略授权 → 直接执行 handler → 审计落库，任何调用都无法绕过。

执行链路不经过 LangGraph 的 ToolNode：授权完成后直接调用注册表里的
handler，因此框架升级不会影响 PEP 的校验与审计逻辑。
CATALOG 仅保留用于模型侧的工具绑定（bind_tools 需要 schema 元数据）。
"""

import json
import time
import uuid
from contextvars import ContextVar

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict

from database.store import log
from security import policy
from security.resources import Origin

from .registry import REGISTRY, TOOLS

# 单次执行的上下文 (state, actor, source, payload, outcome)，由 dispatch 注入。
_execution = ContextVar("tool_execution")

MAX_TOOL_NAME_LOGGED = 100  # 审计日志中工具名的截断长度


class Empty(BaseModel):
    """所有工具都不接受参数：模型只能选择工具，不能填内容。"""

    model_config = ConfigDict(extra="forbid")


def make_tool(name):
    """把注册表条目包装成 StructuredTool，仅供模型绑定使用。"""
    spec = REGISTRY[name]

    def execute():
        state, actor, source, payload, outcome = _execution.get()
        try:
            # 第二道授权：入口已查过一次，执行时再查一次，
            # 防止授权后状态变化（TOCTOU）。
            current = policy.authorize(state, actor, name, source)
        except PermissionError:
            outcome.update(policy.latest.get() or {})
            raise
        if name == "get_evaluations":
            # 忽略调用方 payload；两次决策的字段授权取交集，只能收窄不能扩大。
            payload = [
                f
                for f in current["allowed_fields"]
                if f in outcome["allowed_fields"]
            ]
            outcome["allowed_fields"] = payload
        return json.dumps(spec.handler(state, payload), ensure_ascii=False)

    return StructuredTool.from_function(
        execute,
        name=name,
        description=spec.description or spec.scope,
        args_schema=Empty,
    )


# 模型绑定用的工具目录；dispatch 的执行路径不经过这里。
CATALOG = {name: make_tool(name) for name in REGISTRY}


def available(actor, state):
    """计算绑定给模型的只读工具集：角色可见 + 无触发限制 + 未被禁用 + 已授权。"""
    from security.policy import disabled  # 延迟导入避免循环依赖

    active = policy.node.get()
    if active:
        state, ctx = policy.resolve(state, actor)
        grants = ctx["grants"]
    else:
        grants = [v.scope for v in REGISTRY.values()]
    blocked = disabled(state.get("workspace"), actor)
    return [
        CATALOG[name]
        for name in sorted(TOOLS[actor])
        if REGISTRY[name].origin is Origin.NONE
        and name not in blocked
        and REGISTRY[name].scope in grants
    ]


async def _run(state, actor, name, source, payload, outcome):
    """授权后的执行段：二次授权、字段收窄、调用 handler。"""
    try:
        current = policy.authorize(state, actor, name, source)
    except PermissionError:
        outcome.update(policy.latest.get() or {})
        raise
    if name == "get_evaluations":
        # 两次决策的字段授权取交集，只能收窄不能扩大。
        payload = [
            f for f in current["allowed_fields"] if f in outcome["allowed_fields"]
        ]
        outcome["allowed_fields"] = payload
    return REGISTRY[name].handler(state, payload)


async def dispatch(state, actor, call, source, payload=None):
    """执行一次工具调用并记录审计。无论成败（含被拒绝）都会落日志。"""
    start = time.perf_counter()
    name = call["name"]
    status = "error"
    outcome = {}
    decision_token = policy.latest.set(None)
    try:
        # 入口契约：参数必须为空且调用必须带 id，其余一律拒绝。
        if call.get("args") != {} or not call.get("id"):
            raise ValueError("unexpected_tool_arguments")
        state, _ = policy.resolve(state, actor)
        outcome.update(policy.authorize(state, actor, name, source))
        result = await _run(state, actor, name, source, payload, outcome)
        status = "ok"
        return json.dumps(result, ensure_ascii=False)
    finally:
        if not outcome:
            # 授权前就失败的调用也要留下拒绝记录。
            outcome.update(
                policy.latest.get() or dict(decision="deny", reason="invalid_call")
            )
        policy.latest.reset(decision_token)
        log(
            state,
            "tool",
            actor,
            name[:MAX_TOOL_NAME_LOGGED],
            status,
            start,
            source,
            outcome,
        )


async def invoke(state, actor, name, payload=None):
    """工作流内部调用工具的便捷入口，最终汇入同一个 dispatch 管道。"""
    call = dict(name=name, args={}, id=uuid.uuid4().hex, type="tool_call")
    result = await dispatch(state, actor, call, "workflow", payload)
    return json.loads(result)
