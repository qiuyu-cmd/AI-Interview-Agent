"""报告代理：汇总全部问答与评分，生成第三人称面试报告。"""

from backend.model import generate
from backend.schemas import Report
from tools.executor import invoke

SCORE_DIMENSIONS = ("accuracy", "clarity", "depth")  # 参与加权平均的三个维度


async def reporter(state):
    answers = await invoke(state, "reporter", "get_interview_history")
    ratings = await invoke(state, "reporter", "get_evaluations")
    if not ratings:
        # 无评分时不虚构报告，直接给出空结论。
        report = dict(
            summary="本场未提交回答，没有足够内容进行评分。",
            strengths=[],
            improvements=[],
            score=None,
            dimensions={},
        )
    else:
        report = await generate(
            "面试报告撰写员",
            "为招聘人员用第三人称总结模拟面试，使用候选人指代作答者，所有结论都要能从问答找到依据，给出具体练习方法。不要虚构分数或录用结论。",
            dict(
                position=state["setup"]["position"], answers=answers, ratings=ratings
            ),
            Report,
            actor="reporter",
            state=state,
        )
        dimensions = {
            k: round(sum(a[k] for a in ratings) / len(ratings))
            for k in SCORE_DIMENSIONS
        }
        weights = state["setup"].get("weights")
        if weights:
            weighted_sum = sum(
                dimensions[k] * w for k, w in zip(SCORE_DIMENSIONS, weights)
            )
            score = round(weighted_sum / 100)
        else:
            score = round(sum(dimensions.values()) / len(SCORE_DIMENSIONS))
        report.update(score=score, dimensions=dimensions)
    await invoke(state, "reporter", "generate_report", report)
    state["status"] = "done"
