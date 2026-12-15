from tools.executor import invoke
from backend.model import generate
from backend.schemas import Route


async def supervisor(s):
    topics = await invoke(s, "supervisor", "get_interview_plan")
    if "get_interview_history" in s["reads"] and s["hint"]:
        history = await invoke(s, "supervisor", "get_interview_history")
        last = history[-1] | {"followup": s["hint"]}
    else:
        last = {}
    if not s["followup"] and last.get("followup") and last["answer"] != "（跳过）":
        result = await generate(
            "面试主控官",
            "根据主题、回答和追问建议，决定是否值得追问。回答明显过短、偏题或已经充分则next，存在可深入的具体技术细节才followup。",
            dict(topic=topics[s["index"]], last=last),
            Route,
            actor="supervisor",
            state=s,
        )
        if result["decision"] == "followup":
            s["followup"] = True
            return "interviewer"
    if s["index"] + 1 >= len(topics):
        return "reporter"
    s["index"] += 1
    s["followup"] = False
    return "interviewer"
