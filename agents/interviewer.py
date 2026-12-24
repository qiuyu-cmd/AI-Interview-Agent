"""面试官代理：按当前考点生成一个具体的中文面试问题。"""

from backend import operations
from backend import phases
from backend.model import generate
from backend.schemas import Question
from tools.executor import invoke
from tools.registry import PLAN_STATE

# 面试官可见的历史轮数上限（与 policy 侧的视图投影一致）。
HISTORY_TURNS = 4


async def interviewer(state):
    """使用当前考点和获准的近期问答生成单个问题。"""
    phase = state.get("phase")
    if phase in phases.DIALOGUE:
        state.update(question=phases.DIALOGUE[phase], status="active")
        return
    config = state["setup"]
    progress = await invoke(state, "interviewer", PLAN_STATE)
    history = (
        operations.get_interview_history(state, "interviewer")
        if "get_interview_history" in state["reads"]
        else []
    )
    data = dict(
        position=config["position"],
        level=config["difficulty"],
        experience=config["experience"],
        topic=progress["topic"],
        history=history[-HISTORY_TURNS:],
    )
    if state["followup"]:
        data["followup"] = state["hint"]
    task = f"以{config['style']}语气，只提一个具体的中文面试问题，80字内，适合口语。不要给答案或透露评估。"
    if phase in phases.CORE:
        task += phases.INSTRUCTIONS[phase]
    task += (
        "围绕上一次回答的细节追问，结合追问建议。"
        if state["followup"]
        else "切换到本轮考点，避免重复。"
    )
    question = await generate(
        "面试官", task, data, Question, actor="interviewer", state=state
    )
    state["question"] = question["question"]
    state["status"] = "active"
