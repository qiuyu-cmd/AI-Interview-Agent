"""Deterministic test fixtures for the full graph when the model is unavailable."""


def fixture(name, d):
    if name == "Plan":
        return {
            "topics": [
                "请介绍一个和岗位相关的项目。你在其中负责什么？",
                *d["search_question_bank"],
                "如何衡量改进效果？",
                "说说最困难的一次协作。",
                "如果重做这个项目，你会改变什么？",
                "你下一步打算学习什么？",
            ][:8]
        }
    if name == "Question":
        return {
            "question": (
                "你提到“"
                + d["history"][-1]["answer"][:28]
                + "”。可以用具体数据说明改进效果吗？"
            )
            if d.get("followup") and d.get("history")
            else d["topic"]
        }
    if name == "Route":
        return {"decision": "followup"}
    if name == "Evaluation":
        text = d["history"][-1]["answer"]
        skip = text == "（跳过）"
        digit = any(x.isdigit() for x in text)
        return dict(
            accuracy=0 if skip else 60,
            clarity=0 if skip else min(90, 35 + len(text)),
            depth=0 if skip else 80 if digit else 50,
            evidence="本地演练，未验证内容准确性。"
            + ("已跳过。" if skip else f"回答共{len(text)}字。"),
            suggestion="尝试用背景、行动、结果三个部分描述个人贡献，并加入可验证的数据。",
            followup="补充具体结果" if not digit and not skip else "",
        )
    return dict(
        summary="这是本地演练样例，分数仅用于验证报告流程，不代表能力评估。",
        strengths=[],
        improvements=["用具体指标说明工作效果。", "尝试说明你的选择和备选方案。"],
    )
