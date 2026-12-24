"""主控代理：决定追问（回面试官）还是进入下一考点/结束（进报告员）。"""

from backend import operations
from backend import phases
from backend.model import generate
from backend.schemas import Route
from tools.executor import invoke
from tools.registry import PLAN_STATE


async def supervisor(state):
    """按当轮计划进度和追问建议选择下一节点。"""
    if state.get("phase") in phases.DIALOGUE:
        return "next"
    progress = await invoke(state, "supervisor", PLAN_STATE)
    if "get_interview_history" in state["reads"] and state["hint"]:
        history = operations.get_interview_history(state, "supervisor")
        last = history[-1] | {"followup": state["hint"]}
    else:
        last = {}
    has_hint = bool(last.get("followup"))
    is_skipped = last.get("answer") == phases.SKIP
    if not state["followup"] and has_hint and not is_skipped:
        result = await generate(
            "面试主控官",
            "根据主题、回答和追问建议，决定是否值得追问。回答明显过短、偏题或已经充分则next，存在可深入的具体技术细节才followup。",
            dict(topic=progress["topic"], last=last),
            Route,
            actor="supervisor",
            state=state,
        )
        if result["decision"] == "followup":
            if state.get("phase"):
                return "followup"
            state["followup"] = True
            return "interviewer"
    if state.get("phase"):
        return "next"
    if state["index"] + 1 >= progress["total"]:
        return "reporter"
    state["index"] += 1
    state["followup"] = False
    return "interviewer"
