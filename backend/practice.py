"""模型不可用时的确定性演练夹具，覆盖完整工作流图。"""

from backend import phases

PLAN_TOPICS = (
    "请介绍一个和岗位相关的项目。你在其中负责什么？",
    "如何衡量改进效果？",
    "说说最困难的一次协作。",
    "如果重做这个项目，你会改变什么？",
    "你下一步打算学习什么？",
    "遇到意见分歧时，你如何推动团队达成一致？",
    "请举例说明你如何验证交付质量。",
    "时间不足时，你如何决定工作优先级？",
)
MAX_TOPICS = 8


def fixture(name, data):
    """按 schema 名返回确定性的演练输出。"""
    if name == "Plan":
        if data.get("考点顺序"):
            return {"topics": phases.example_topics(data["题量"])}
        return {"topics": list(PLAN_TOPICS[:MAX_TOPICS])}
    if name == "Question":
        has_history = bool(data.get("history"))
        if data.get("followup") and has_history:
            excerpt = data["history"][-1]["answer"][:28]
            return {"question": f"你提到“{excerpt}”。可以用具体数据说明改进效果吗？"}
        return {"question": data["topic"]}
    if name == "Route":
        return {"decision": "followup"}
    if name == "Evaluation":
        text = data["history"][-1]["answer"]
        is_skipped = text == phases.SKIP
        has_digit = any(x.isdigit() for x in text)
        depth = 0 if is_skipped else (80 if has_digit else 50)
        evidence = "本地演练，未验证内容准确性。" + (
            "已跳过。" if is_skipped else f"回答共{len(text)}字。"
        )
        followup = "" if (has_digit or is_skipped) else "补充具体结果"
        return dict(
            accuracy=0 if is_skipped else 60,
            clarity=0 if is_skipped else min(90, 35 + len(text)),
            depth=depth,
            evidence=evidence,
            suggestion="尝试用背景、行动、结果三个部分描述个人贡献，并加入可验证的数据。",
            followup=followup,
        )
    # Report
    return dict(
        summary="这是本地演练样例，分数仅用于验证报告流程，不代表能力评估。",
        strengths=[],
        improvements=["用具体指标说明工作效果。", "尝试说明你的选择和备选方案。"],
    )
