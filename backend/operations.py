"""后端业务操作。处理函数只供受控执行器使用，不生成模型工具描述。"""

import json
import re

from backend import phases
from backend.schemas import Evaluation
from security.fields import HISTORY_FIELDS
from security.fields import HISTORY_LIMITS
from security.fields import project_evaluation
from security.provenance import stamp
from security.resources import Capability
from security.resources import Origin
from security.resources import Resource
from security.resources import ResourceKind
from security.resources import SideEffect

# 演示版只提取固定技能，避免将任意简历文本作为指令传给模型。
SKILL_LABELS = (
    "Python",
    "Java",
    "TypeScript",
    "JavaScript",
    "C++",
    "React",
    "Vue",
    "FastAPI",
    "Redis",
    "MySQL",
    "PostgreSQL",
    "Docker",
    "Kubernetes",
    "Linux",
    "数据分析",
    "用户研究",
    "产品设计",
    "网络安全",
    "项目管理",
    "机器学习",
)
EXPORT_FIELDS = ("resume_version", "report", "answers")


def _history(state, limit):
    """按身份限制问答轮数并剔除评分。"""
    from security.policy import node  # 延迟导入，避免策略与业务声明循环引用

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


OPERATIONS = {
    "get_candidate_profile": Capability(
        scope="profile.read",
        resource=Resource(ResourceKind.CANDIDATE_PROFILE, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
        handler=_candidate_profile,
    ),
    "get_resume": Capability(
        scope="resume.read",
        resource=Resource(ResourceKind.RESUME, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
        handler=_resume,
    ),
    "get_job_description": Capability(
        scope="job.read",
        resource=Resource(ResourceKind.JOB_DESCRIPTION, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
        handler=_job_description,
    ),
    "get_interview_history": Capability(
        scope="interview.read",
        resource=Resource(ResourceKind.INTERVIEW_HISTORY, "{self}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
        handler=_history,
    ),
    "get_evaluations": Capability(
        scope="evaluation.read",
        resource=Resource(ResourceKind.EVALUATION, "{self}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
        handler=_evaluations,
    ),
    "save_interview_plan": Capability(
        scope="plan.write",
        resource=Resource(ResourceKind.INTERVIEW_PLAN, "{self}/plan"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_save_interview_plan,
        contract=("topics",),
    ),
    "save_answer": Capability(
        scope="answer.write",
        resource=Resource(ResourceKind.ANSWER, "{self}/answers"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_save_answer,
        contract=("index", "followup", "question", "answer"),
    ),
    "save_evaluation": Capability(
        scope="evaluation.write",
        resource=Resource(ResourceKind.EVALUATION, "{self}/answers/last"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_save_evaluation,
        contract=tuple(Evaluation.model_fields),
    ),
    "generate_report": Capability(
        scope="report.write",
        resource=Resource(ResourceKind.REPORT, "{self}/report"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_generate_report,
        contract=("summary", "strengths", "improvements", "score", "dimensions"),
    ),
    "export_report": Capability(
        scope="report.export",
        resource=Resource(ResourceKind.REPORT, "{self}/report"),
        side_effect=SideEffect.LOCAL,
        origin=Origin.LOCAL,
        handler=_export_report,
    ),
}
