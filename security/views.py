"""Pass a detached, minimum view into each graph node. No raw answers or resume."""

from copy import deepcopy
from tools.executor import available
from .fields import project_evaluation
from .policy import authorize

FIELDS = {
    "planner": ("mode", "position", "experience", "difficulty", "focus", "count"),
    "interviewer": ("position", "experience", "difficulty", "style"),
    "supervisor": (),
    "evaluator": ("position", "focus", "rubric"),
    "reporter": ("position", "weights"),
}
OUTPUTS = {
    "planner": (),
    "interviewer": ("question", "status"),
    "supervisor": ("index", "followup"),
    "evaluator": (),
    "reporter": ("status",),
}


def project(state, actor):
    decision = authorize(state, actor, "__node__", "runtime")
    reads = {t.name for t in available(actor, state)}
    cfg = state["setup"]
    view = dict(
        id=state["id"],
        reads=reads,
        setup={k: deepcopy(cfg[k]) for k in FIELDS[actor] if k in cfg},
    )
    if actor == "planner":
        view.update(
            has_resume="get_resume" in reads and bool(cfg.get("resume")),
            has_jd="get_job_description" in reads and bool(cfg.get("jd")),
        )
    if actor in ("interviewer", "supervisor"):
        view.update(index=state["index"], followup=state["followup"], hint="")
        if state["answers"] and "get_interview_history" in reads:
            evaluation = state["answers"][-1].get("evaluation", {})
            allowed = project_evaluation(evaluation, decision["allowed_fields"])
            view["hint"] = allowed.get("followup", "")
        if actor == "interviewer" and not view["hint"]:
            view["followup"] = False
    return view


def merge(state, actor, view):
    for k in OUTPUTS[actor]:
        state[k] = view[k]
