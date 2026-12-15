from tools.executor import invoke
from backend.model import generate
from backend.schemas import Question


async def interviewer(s):
    cfg = s["setup"]
    topics = await invoke(s, "interviewer", "get_interview_plan")
    history = (
        await invoke(s, "interviewer", "get_interview_history")
        if "get_interview_history" in s["reads"]
        else []
    )
    data = dict(
        position=cfg["position"],
        level=cfg["difficulty"],
        experience=cfg["experience"],
        topic=topics[s["index"]],
        history=history[-4:],
    )
    if s["followup"]:
        data["followup"] = s["hint"]
    task = f"以{cfg['style']}语气，只提一个具体的中文面试问题，80字内，适合口语。不要给答案或透露评估。"
    task += (
        "围绕上一次回答的细节追问，结合追问建议。"
        if s["followup"]
        else "切换到本轮考点，避免重复。"
    )
    question = await generate(
        "面试官", task, data, Question, actor="interviewer", state=s
    )
    s["question"] = question["question"]
    s["status"] = "active"
