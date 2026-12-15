"""One reusable LangGraph ToolNode for workflow and model-originated operations."""

from contextvars import ContextVar
import json, time, uuid
from langchain_core.tools import StructuredTool
from langchain_core.messages import AIMessage
from langgraph.prebuilt import ToolNode
from langgraph.graph import START, END, StateGraph, MessagesState
from pydantic import BaseModel, ConfigDict
from database.store import log
from security import policy
from .registry import REGISTRY, TOOLS, DESCRIPTIONS

_execution = ContextVar("tool_execution")


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


def make_tool(name):
    scope, _, fn = REGISTRY[name]

    def execute():
        state, actor, source, payload, outcome = _execution.get()
        try:
            current = policy.authorize(state, actor, name, source)
        except PermissionError:
            outcome.update(policy.latest.get() or {})
            raise
        if name == "get_evaluations":
            # Ignore caller payload. A second decision may narrow but never expand the first.
            payload = [
                f for f in current["allowed_fields"] if f in outcome["allowed_fields"]
            ]
            outcome["allowed_fields"] = payload
        return json.dumps(fn(state, payload), ensure_ascii=False)

    return StructuredTool.from_function(
        execute, name=name, description=DESCRIPTIONS.get(name, scope), args_schema=Empty
    )


CATALOG = {name: make_tool(name) for name in REGISTRY}
builder = StateGraph(MessagesState)
builder.add_node("tools", ToolNode(list(CATALOG.values()), handle_tool_errors=False))
builder.add_edge(START, "tools")
builder.add_edge("tools", END)
executor = builder.compile()


def available(actor, state):
    from security.policy import disabled

    active = policy.node.get()
    if active:
        state, ctx = policy.resolve(state, actor)
        grants = ctx["grants"]
    else:
        grants = [v[0] for v in REGISTRY.values()]
    blocked = disabled(state.get("workspace"), actor)
    return [
        CATALOG[n]
        for n in sorted(TOOLS[actor])
        if REGISTRY[n][1] == "none" and n not in blocked and REGISTRY[n][0] in grants
    ]


async def dispatch(state, actor, call, source, payload=None):
    start = time.perf_counter()
    name = call["name"]
    status = "error"
    outcome = {}
    token = None
    decision_token = policy.latest.set(None)
    try:
        if call.get("args") != {} or not call.get("id"):
            raise ValueError("unexpected_tool_arguments")
        state, _ = policy.resolve(state, actor)
        outcome.update(policy.authorize(state, actor, name, source))
        token = _execution.set((state, actor, source, payload, outcome))
        msg = AIMessage(content="", tool_calls=[call])
        output = await executor.ainvoke({"messages": [msg]})
        result = output["messages"][-1]
        if result.status != "success":
            raise RuntimeError("tool_failed")
        status = "ok"
        return result
    finally:
        if token is not None:
            _execution.reset(token)
        if not outcome:
            outcome.update(
                policy.latest.get() or dict(decision="deny", reason="invalid_call")
            )
        policy.latest.reset(decision_token)
        log(state, "tool", actor, name[:100], status, start, source, outcome)


async def invoke(state, actor, name, payload=None):
    call = dict(name=name, args={}, id=uuid.uuid4().hex, type="tool_call")
    result = await dispatch(state, actor, call, "workflow", payload)
    return json.loads(result.content)
