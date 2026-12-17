"""主控代理：决定追问（回面试官）还是进入下一考点/结束（进报告员）。"""

from backend.model import generate
from backend.schemas import Route
from tools.executor import invoke
from tools.registry import PLAN_STATE

SKIPPED_ANSWER = "（跳过）"  # 跳过作答的占位文本，不据此追问


async def supervisor(state):
    """按当轮计划进度和追问建议选择下一节点。"""
    progress = await invoke(state, "supervisor", PLAN_STATE)
    if "get_interview_history" in state["reads"] and state["hint"]:
        history = await invoke(state, "supervisor", "get_interview_history")
        last = history[-1] | {"followup": state["hint"]}
    else:
        last = {}
    has_hint = bool(last.get("followup"))
    is_skipped = last.get("answer") == SKIPPED_ANSWER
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
            state["followup"] = True
            return "interviewer"
    if state["index"] + 1 >= progress["total"]:
        return "reporter"
    state["index"] += 1
    state["followup"] = False
    return "interviewer"
