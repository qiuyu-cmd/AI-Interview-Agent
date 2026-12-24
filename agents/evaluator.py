"""评估代理：只对最后一轮回答评分，并可能给出追问方向。"""

from backend import operations
from backend import phases
from backend.model import generate
from backend.model import mode
from backend.model import request_action
from backend.schemas import Evaluation
from backend.schemas import note_content
from tools.executor import invoke
from tools.registry import RECORD_NOTE

# 评估器可见的历史轮数上限（与 policy 侧的视图投影一致）。
HISTORY_TURNS = 2


async def evaluator(state):
    """只有考察阶段进入评分，日常对话不写入分数。"""
    if state.get("phase") in phases.DIALOGUE:
        return
    history = operations.get_interview_history(state, "evaluator")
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
    operations.save_evaluation(state, result)
    # 在线笔记可选，不申请也保留评分。离线演练仍按固定流程写入。
    if mode.get() != "local":
        await request_action(state, "evaluator", RECORD_NOTE)
        return
    note = dict(
        topic=state.get("phase", "quick"), content=note_content(result["evidence"])
    )
    await invoke(state, "evaluator", RECORD_NOTE, note)
