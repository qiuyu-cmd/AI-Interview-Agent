from tools.executor import invoke
from backend.model import generate
from backend.schemas import Evaluation


async def evaluator(s):
    history = await invoke(s, "evaluator", "get_interview_history")
    result = await generate(
        "面试评估员",
        "只评估最后一轮回答。按准确性、表达清晰度、深度分别给0到100整数分。evidence写出本回答的具体依据，suggestion给出改进建议和可参考的答题思路。确有值得深挖的遗漏时在followup写追问方向，否则留空。拒答、空泛回答不虚构亮点。",
        dict(
            position=s["setup"]["position"],
            history=history[-2:],
            focus=s["setup"].get("focus"),
            scoring_criteria=s["setup"].get("rubric"),
        ),
        Evaluation,
        actor="evaluator",
        state=s,
    )
    await invoke(s, "evaluator", "save_evaluation", result)
