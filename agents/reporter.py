from tools.executor import invoke
from backend.model import generate
from backend.schemas import Report


async def reporter(s):
    answers = await invoke(s, "reporter", "get_interview_history")
    ratings = await invoke(s, "reporter", "get_evaluations")
    if not ratings:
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
            dict(position=s["setup"]["position"], answers=answers, ratings=ratings),
            Report,
            actor="reporter",
            state=s,
        )
        dims = {
            k: round(sum(a[k] for a in ratings) / len(ratings))
            for k in ("accuracy", "clarity", "depth")
        }
        weights = s["setup"].get("weights")
        score = (
            round(
                sum(
                    dims[k] * w
                    for k, w in zip(("accuracy", "clarity", "depth"), weights)
                )
                / 100
            )
            if weights
            else round(sum(dims.values()) / 3)
        )
        report.update(score=score, dimensions=dims)
    await invoke(s, "reporter", "generate_report", report)
    s["status"] = "done"
