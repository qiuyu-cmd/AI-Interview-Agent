"""约束五个 Agent 的模型输入。授权快照只在本节点有效，不进入共享状态。"""

from copy import deepcopy

from backend import phases
from backend.operations import SKILL_LABELS
from security.fields import HISTORY
from security.fields import HISTORY_FIELDS
from security.fields import project_evaluation
from tools.registry import PLAN_STATE


# 键为模型收到的字段，值为节点已获准读取的配置字段。
CONFIG_KEYS = {
    "planner": {"题量": "count", "考察维度": "focus"},
    "interviewer": {
        "position": "position",
        "experience": "experience",
        "level": "difficulty",
    },
    "evaluator": {
        "position": "position",
        "focus": "focus",
        "scoring_criteria": "rubric",
    },
    "supervisor": {},
    "reporter": {"position": "position"},
}
PLANNER_READS = {
    "get_candidate_profile": "岗位信息",
    "get_resume": "简历技能",
    "get_job_description": "岗位描述",
}


def start_context(actor: str, view: dict) -> dict:
    """固定本次节点允许使用的配置与追问建议，隔离后续对视图的修改。"""
    config = view["setup"]
    expected = {
        key: config[field]
        for key, field in CONFIG_KEYS[actor].items()
        if field in config
    }
    if actor == "planner":
        layout = phases.topic_phases(config["count"])
        if layout:
            expected["考点顺序"] = [phases.LABELS[phase] for phase in layout]
    if actor == "interviewer":
        expected["history"] = []
        if view["followup"] and view["hint"]:
            expected["followup"] = view["hint"]
    return {"expected": deepcopy(expected), "hint": view.get("hint", "")}


def _history_result(state: dict, actor: str, limit: int, result: object) -> bool:
    rows = state["answers"]
    if actor in {"evaluator", "reporter"}:
        rows = [row for row in rows if row.get("phase") not in phases.DIALOGUE]
    allowed = [{key: row[key] for key in HISTORY_FIELDS} for row in rows[-limit:]]
    return result == allowed and all(
        type(value) is str for row in allowed for value in row.values()
    )


def _valid_read(state, actor, name, grant, result):
    """独立核对读取结果，拒绝额外字段、超量历史和错误的资源值。"""
    if name == HISTORY:
        return _history_result(state, actor, grant["history_limit"], result)
    if name == "get_evaluations":
        return result == [
            project_evaluation(row["evaluation"], grant["allowed_fields"])
            for row in state["answers"]
            if "evaluation" in row and row.get("phase") not in phases.DIALOGUE
        ]
    if name == PLAN_STATE:
        index = state["index"]
        topic = state["plan"][index]
        expected = dict(index=index, total=len(state["plan"]), topic=topic)
        if "phase" in state:
            expected["phase"] = state["phase"]
        return type(topic) is str and result == expected
    config = state["setup"]
    if name == "get_candidate_profile":
        fields = ("position", "experience", "difficulty")
        return result == {key: config[key] for key in fields} and all(
            type(value) is str for value in result.values()
        )
    if name == "get_job_description":
        return type(result) is str and result == config["jd"]
    if name == "get_resume":
        if not isinstance(result, dict) or set(result) != {"skills"}:
            return False
        skills = result["skills"]
        return isinstance(skills, list) and all(item in SKILL_LABELS for item in skills)
    return False


def check_read(state, actor, name, grant, result, context):
    """验证工具返回，再将合规的结果按角色登记到独立的模型输入快照。"""
    if not _valid_read(state, actor, name, grant, result):
        raise PermissionError("invalid_read_result")
    if context is None:
        return
    expected = context["expected"]
    if actor == "planner":
        expected[PLANNER_READS[name]] = deepcopy(result)
    elif name == PLAN_STATE:
        expected["topic"] = result["topic"]
    elif name == "get_evaluations":
        expected["ratings"] = deepcopy(result)
    elif name == HISTORY:
        if actor == "supervisor":
            if result and context["hint"]:
                expected["last"] = result[-1] | {"followup": context["hint"]}
        else:
            key = "answers" if actor == "reporter" else "history"
            expected[key] = deepcopy(result)
