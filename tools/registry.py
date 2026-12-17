"""面试 Agent 工具注册表，仅包含正式架构约定的四项能力。"""

from security.resources import Capability
from security.resources import Origin
from security.resources import Resource
from security.resources import ResourceKind
from security.resources import SideEffect

PLAN_STATE = "get_plan_state"
LEGACY_PLAN_READ = "get_interview_plan"  # 兼容旧工作区的禁用记录。


def _plan_state(state: dict, _payload: object) -> dict:
    """只返回当前进度，防止模型获得未来题目或其他场次的计划。"""
    topics = state["plan"]
    index = state["index"]
    if not 0 <= index < len(topics):
        raise PermissionError("invalid_plan_index")
    return {"index": index, "total": len(topics), "topic": topics[index]}


REGISTRY = {
    # 三项写操作等待阶段授权规则，禁止提前接入模型。
    PLAN_STATE: Capability(
        scope="plan.read",
        resource=Resource(ResourceKind.INTERVIEW_PLAN, "{self}/plan"),
        side_effect=SideEffect.NONE,
        origin=Origin.NONE,
        handler=_plan_state,
        description="查询当前面试的计划进度",
    ),
    "record_note": Capability(
        scope="note.write",
        resource=Resource(ResourceKind.INTERVIEW_NOTE, "{self}/notes"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=None,
        enabled=False,
    ),
    "advance_phase": Capability(
        scope="phase.advance",
        resource=Resource(ResourceKind.INTERVIEW_PHASE, "{self}/phase"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=None,
        enabled=False,
    ),
    "end_interview": Capability(
        scope="interview.end",
        resource=Resource(ResourceKind.INTERVIEW_SESSION, "{self}/status"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=None,
        enabled=False,
    ),
}


# 执行身份沿用已有图节点 ID，与登录用户角色 candidate / hr 分开。
ACTORS = {
    "planner": "Plan Service",
    "interviewer": "Interview Agent",
    "supervisor": "InterviewWorkflow",
    "evaluator": "Assessment Observer",
    "reporter": "Report Job",
    "session_service": "Session Service",
    "guardrail_observer": "Guardrail Observer",
    "vision_observer": "Vision Observer",
}

# 模型端采用显式白名单。注册新能力不自动获得调用权。
TOOLS = {
    "interviewer": frozenset({PLAN_STATE}),
}
