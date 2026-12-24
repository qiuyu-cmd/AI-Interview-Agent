"""向图节点传递脱离原文的最小视图。原始答案与简历永不直接进入节点。"""

from copy import deepcopy

from .catalog import GRANTS
from .execution import read_access
from .fields import project_evaluation
from .model_inputs import start_context
from .policy import authorize
from .policy import resolve

# 各节点可见的 setup 字段白名单。
VIEW_FIELDS = {
    "planner": ("focus", "count"),
    "interviewer": ("position", "experience", "difficulty", "style"),
    "supervisor": (),
    "evaluator": ("position", "focus", "rubric"),
    "reporter": ("position", "weights"),
}

# 各节点允许回写主状态的字段白名单。
OUTPUT_FIELDS = {
    "planner": (),
    "interviewer": ("question", "status"),
    "supervisor": ("index", "followup"),
    "evaluator": (),
    "reporter": (),
}


def project(state, actor):
    """构造节点视图：先过节点级授权，再按白名单裁剪字段。"""
    decision = authorize(state, actor, "__node__", "runtime")
    reads = read_access(actor, state, GRANTS)
    config = state["setup"]
    view = dict(
        id=state["id"],
        reads=reads,
        setup={k: deepcopy(config[k]) for k in VIEW_FIELDS[actor] if k in config},
    )
    if actor in {"evaluator", "supervisor", "interviewer"} and "phase" in state:
        view["phase"] = state["phase"]
    if actor == "planner":
        # 规划师只感知材料是否存在，不接触内容本身。
        view.update(
            has_resume="get_resume" in reads and bool(config.get("resume")),
            has_jd="get_job_description" in reads and bool(config.get("jd")),
        )
    if actor in ("interviewer", "supervisor"):
        view.update(index=state["index"], followup=state["followup"], hint="")
        if state["answers"] and "get_interview_history" in reads:
            # 追问建议只取上一轮评分中被授权的字段。
            evaluation = state["answers"][-1].get("evaluation", {})
            allowed = project_evaluation(evaluation, decision["allowed_fields"])
            view["hint"] = allowed.get("followup", "")
        if actor == "interviewer" and not view["hint"]:
            view["followup"] = False  # 没有授权的建议时禁止追问
    _, context = resolve(state, actor)
    context["model_input"] = start_context(actor, view)
    return view


def merge(state, actor, view):
    """只回写该节点被允许的字段，其余修改一律丢弃。"""
    for key in OUTPUT_FIELDS[actor]:
        state[key] = view[key]
