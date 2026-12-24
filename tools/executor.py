"""四个正式工具的入口。模型和工作流按各自的白名单调用。"""

import json
import uuid

from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from pydantic import ConfigDict

from security import execution
from security import pep
from security import policy
from security.catalog import WORKFLOW
from security.interview import calls
from security.resources import Origin
from tools.registry import REGISTRY
from tools.registry import TOOLS

ASSIGNMENTS_BY_SOURCE = {"model": TOOLS, "workflow": WORKFLOW}


class Empty(BaseModel):
    """模型端不接受参数。业务参数仅由授权工作流提供。"""

    model_config = ConfigDict(extra="forbid")


def make_tool(name: str, *, actor: str | None = None) -> StructuredTool:
    """构造模型可见的参数描述，所有执行必须经过 dispatch。"""
    spec = REGISTRY.get(name)
    if not spec or not spec.enabled:
        raise PermissionError("tool_not_available")
    if spec.origin is not Origin.NONE and not (
        spec.origin is Origin.GUARDED and name in TOOLS.get(actor, ())
    ):
        raise PermissionError("tool_not_available")

    def reject_direct_call():
        raise PermissionError("dispatch_required")

    return StructuredTool.from_function(
        reject_direct_call, name=name, description=spec.description, args_schema=Empty
    )


CATALOG = {
    name: make_tool(name)
    for name, spec in REGISTRY.items()
    if spec.enabled and spec.origin is Origin.NONE
}


def available(actor: str, state: dict) -> list[StructuredTool]:
    """常规生成只提供只读工具，写入申请在对应节点单独绑定。"""
    names = execution.read_access(actor, state, TOOLS)
    return [CATALOG[name] for name in sorted(names)]


async def dispatch(state, actor, call, source, payload=None):
    """两个工具来源均只允许注册表中的名称，不能用字符串调用后端函数。"""
    name = call["name"]
    with execution.audit(state, actor, name, source, "tool") as outcome:
        pep.check_call(call)
        spec = REGISTRY.get(name)
        if spec is None:
            raise PermissionError("tool_not_available")
        payload = calls.normalize_payload(actor, name, source, payload, outcome)
        state, ctx = policy.resolve(state, actor)
        if source == "model" and spec.origin is not Origin.NONE:
            if ctx.get("model_action") != name or name not in TOOLS.get(actor, ()):
                raise PermissionError("tool_not_available")
            payload = calls.model_payload(state, name, outcome)
        outcome.update(calls.authorize(policy, state, actor, name, source, payload))
        pep.check_access(spec, ASSIGNMENTS_BY_SOURCE, actor, name, source)
        result = execution.run(state, actor, name, source, payload, outcome, spec.handler)
        return json.dumps(result, ensure_ascii=False)


async def invoke(state, actor, name, payload=None):
    """工作流通过名称调用正式工具。"""
    call = dict(name=name, args={}, id=uuid.uuid4().hex, type="tool_call")
    result = await dispatch(state, actor, call, "workflow", payload)
    return json.loads(result)
