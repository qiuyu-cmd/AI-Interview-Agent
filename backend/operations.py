"""面试业务函数。由后端代码直接调用，独立于工具注册与分发。"""

import json
import re

from backend import phases
from security import execution
from security.context import node
from security.fields import HISTORY_FIELDS
from security.fields import HISTORY_LIMITS
from security.fields import project_evaluation
from security.fields import SKILL_LABELS
from security.interview.validators import EXPORT_FIELDS
from security.provenance import stamp

def _history(state, limit):
    """按身份限制问答轮数并剔除评分。"""
    actor = node.get()[1]["actor"]
    limit = (
        HISTORY_LIMITS[actor] if limit is None else min(limit, HISTORY_LIMITS[actor])
    )
    records = state["answers"]
    if actor in {"reporter", "evaluator"}:
        # 开场介绍和候选人反问不交给评分模型，也不进入报告模型的评分依据。
        records = [row for row in records if row.get("phase") not in phases.DIALOGUE]
    return [{key: row[key] for key in HISTORY_FIELDS} for row in records[-limit:]]


def _evaluations(state, fields):
    """按授权字段提取评分记录。"""
    return [
        project_evaluation(row["evaluation"], fields)
        for row in state["answers"]
        if "evaluation" in row and row.get("phase") not in phases.DIALOGUE
    ]


def _candidate_profile(state, _):
    """返回规划所需的基本信息。"""
    return {k: state["setup"][k] for k in ("position", "experience", "difficulty")}


def _resume(state, _):
    """从本次任务绑定的简历中提取技能标签。"""
    # 只传词表命中的规范化标签，候选人的自由文本和联系方式不进入规划提示词。
    text = state["setup"]["resume"].casefold()
    skills = []
    for label in SKILL_LABELS:
        pattern = re.escape(label.casefold())
        if label.isascii():
            # 英文技能按完整单词匹配，避免把 JavaScript 同时统计成 Java。
            pattern = rf"(?<![a-z0-9]){pattern}(?![a-z0-9])"
        if re.search(pattern, text):
            skills.append(label)
    return {"skills": skills}


def _job_description(state, _):
    """读取 HR 发布的岗位要求。"""
    return state["setup"]["jd"]


def _save_interview_plan(state, payload):
    """保存已校验的面试考点。"""
    state.update(plan=payload["topics"])


def _save_answer(state, payload):
    """保存本轮候选人回答并标记来源。"""
    # 答案文本源自外部用户输入：盖 external 标记，下游读取时可感知
    # "这段内容不可全信"（ASI06 记忆投毒的溯源防御）。
    # 评估/报告/计划均为内部 agent 产出，无标记即默认内部可信。
    record = stamp(payload, trusted=False)
    if "phase" in state:
        record["phase"] = state["phase"]
    state["answers"].append(record)


def _save_evaluation(state, payload):
    """将评分关联到最近一次回答。"""
    state["answers"][-1].update(evaluation=payload)


def _generate_report(state, payload):
    """保存汇总报告。"""
    state.update(report=payload)


def _export_report(state, _):
    """序列化当前 HR 获准下载的记录。"""
    return json.dumps(
        {
            "task_id": state.get("task_id"),
            "candidate_id": state.get("user_id"),
            "candidate_name": state.get("candidate_name"),
            "position": state["setup"]["position"],
            **{key: state.get(key) for key in EXPORT_FIELDS},
            "weights": state["setup"].get("weights"),
        },
        ensure_ascii=False,
        indent=2,
    )


def get_candidate_profile(view):
    """返回规划所需的候选人信息。"""
    return execution.business(view, "planner", "get_candidate_profile", _candidate_profile)


def get_resume(view):
    """提取本次任务允许读取的技能。"""
    return execution.business(view, "planner", "get_resume", _resume)


def get_job_description(view):
    """读取本次任务的岗位描述。"""
    return execution.business(view, "planner", "get_job_description", _job_description)


def get_interview_history(view, actor):
    """按当前节点获准的字段和轮数读取问答。"""
    return execution.business(view, actor, "get_interview_history", _history)


def get_evaluations(view):
    """仅向报告节点提供授权评分字段。"""
    return execution.business(view, "reporter", "get_evaluations", _evaluations)


def save_interview_plan(view, payload):
    """保存规划节点生成的考点。"""
    return execution.business(
        view, "planner", "save_interview_plan", _save_interview_plan, payload
    )


def save_answer(state, payload):
    """由会话服务保存本轮回答。"""
    return execution.business(state, "session_service", "save_answer", _save_answer, payload)


def save_evaluation(view, payload):
    """仅由评估节点保存本轮评分。"""
    return execution.business(view, "evaluator", "save_evaluation", _save_evaluation, payload)


def generate_report(view, payload):
    """保存报告节点生成的报告。"""
    return execution.business(view, "reporter", "generate_report", _generate_report, payload)


def export_report(state):
    """在 HR 导出上下文中生成下载内容。"""
    return execution.business(state, "session_service", "export_report", _export_report)
