"""面试 Agent 工具注册表，仅包含正式架构约定的四项能力。"""

from backend import phases
from backend.schemas import NoteInput
from backend.schemas import note_content
from security.resources import Capability
from security.resources import Origin
from security.resources import Resource
from security.resources import ResourceKind
from security.resources import SideEffect

PLAN_STATE = "get_plan_state"
RECORD_NOTE = "record_note"
ADVANCE_PHASE = "advance_phase"
END_INTERVIEW = "end_interview"
LEGACY_PLAN_READ = "get_interview_plan"  # 兼容旧工作区的禁用记录。


def _plan_state(state: dict, _payload: object) -> dict:
    """只返回当前进度，防止模型获得未来题目或其他场次的计划。"""
    topics = state["plan"]
    index = state["index"]
    if not 0 <= index < len(topics):
        raise PermissionError("invalid_plan_index")
    result = {"index": index, "total": len(topics), "topic": topics[index]}
    phase = state.get("phase")
    if phase:
        result["phase"] = phase
        if phase not in phases.CORE:
            result.pop("topic")
    return result


def expected_note(state: dict) -> dict:
    """从执行前的可信快照重建本轮允许追加的唯一笔记。"""
    answer = state["answers"][-1]
    rating = answer["evaluation"]
    phase = state.get("phase", "quick")
    return dict(
        turn=len(state["answers"]),
        phase=phase,
        index=answer["index"],
        followup=answer["followup"],
        skipped=answer["answer"] == phases.SKIP,
        needs_followup=bool(rating.get("followup")),
        topic=phase,
        content=note_content(rating["evidence"]),
    )


def _record_note(state: dict, payload: dict) -> None:
    """仅在当前场次追加本轮笔记，禁止改写已有记录。"""
    expected = expected_note(state)
    if payload != {key: expected[key] for key in NoteInput.model_fields}:
        raise PermissionError("note_binding_mismatch")
    notes = state.setdefault("notes", [])
    if any(note["turn"] == expected["turn"] for note in notes):
        raise PermissionError("duplicate_round_note")
    notes.append(expected)


def _advance_phase(state: dict, _payload: object) -> None:
    """目标阶段只能由顺序表推导，调用者无法指定跳转目标。"""
    state["phase"] = phases.successor(state["phase"])


def _end_interview(state: dict, _payload: object) -> None:
    """报告生成后才可关闭当前场次，禁止改动报告或其他状态。"""
    if state["status"] != "active" or not state.get("report"):
        raise PermissionError("interview_not_ready")
    state["status"] = "done"


REGISTRY = {
    PLAN_STATE: Capability(
        scope="plan.read",
        resource=Resource(ResourceKind.INTERVIEW_PLAN, "{self}/plan"),
        side_effect=SideEffect.NONE,
        origin=Origin.NONE,
        handler=_plan_state,
        description="查询当前面试的计划进度",
    ),
    RECORD_NOTE: Capability(
        scope="note.write",
        resource=Resource(ResourceKind.INTERVIEW_NOTE, "{self}/notes"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_record_note,
        contract=tuple(NoteInput.model_fields),
    ),
    ADVANCE_PHASE: Capability(
        scope="phase.advance",
        resource=Resource(ResourceKind.INTERVIEW_PHASE, "{self}/phase"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_advance_phase,
        contract=(),
    ),
    END_INTERVIEW: Capability(
        scope="interview.end",
        resource=Resource(ResourceKind.INTERVIEW_SESSION, "{self}/status"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        handler=_end_interview,
        contract=(),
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
