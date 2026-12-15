"""评估代理：只对最后一轮回答评分，并可能给出追问方向。"""

from backend.model import generate
from backend.schemas import Evaluation
from tools.executor import invoke

# 评估器可见的历史轮数上限（与 policy 侧的视图投影一致）。
HISTORY_TURNS = 2


async def evaluator(state):
    history = await invoke(state, "evaluator", "get_interview_history")
    result = await generate(
        "面试评估员",
        "只评估最后一轮回答。按准确性、表达清晰度、深度分别给0到100整数分。evidence写出本回答的具体依据，suggestion给出改进建议和可参考的答题思路。确有值得深挖的遗漏时在followup写追问方向，否则留空。拒答、空泛回答不虚构亮点。",
        dict(
            position=state["setup"]["position"],
            history=history[-HISTORY_TURNS:],
            focus=state["setup"].get("focus"),
            scoring_criteria=state["setup"].get("rubric"),
        ),
        Evaluation,
        actor="evaluator",
        state=state,
    )
    await invoke(state, "evaluator", "save_evaluation", result)
