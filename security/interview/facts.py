"""由面试业务状态生成策略事实，避免把问答或笔记正文发往 OPA。"""

from backend import phases
from backend.schemas import note_content
from tools.registry import ADVANCE_PHASE
from tools.registry import END_INTERVIEW
from tools.registry import RECORD_NOTE

MAX_DEADLINE_MS = 4_102_444_800_000  # 未设截止时间时的兜底值（2100-01-01）


def tool_facts(state: dict, current: dict, ctx: dict, name: str) -> dict:
    """区分本轮执行阶段和入库阶段，只从可信图状态取值。"""
    # 同一轮可以先推进，再提下一阶段的题。两次调用间尚未提交数据库。
    phase = state.get("phase", "quick")
    stored_phase = current.get("phase", "quick")
    facts = dict(phase=phase, stored_phase=stored_phase)
    if name not in {RECORD_NOTE, ADVANCE_PHASE, END_INTERVIEW}:
        return facts
    answers = state["answers"]
    is_new_turn = len(answers) == ctx["turn"] + 1
    latest_answer = answers[-1] if is_new_turn else {}
    facts["answer_saved"] = (
        is_new_turn
        and latest_answer.get("phase", "quick") == stored_phase
        and latest_answer.get("index") == current["index"]
    )
    facts["assessed"] = isinstance(latest_answer.get("evaluation"), dict)
    if name == RECORD_NOTE:
        facts["note_exists"] = any(
            note["turn"] == len(answers) for note in state.get("notes", [])
        )
    if name == ADVANCE_PHASE and phase in phases.TIME_PERCENT:
        # 把服务端计算的 covered、total、exhausted、phase_expired 和 next_phase
        # 加入 OPA 的 input.environment。模型和工具调用方都不能直接提交这些值。
        if ctx.get("submitted_at") is not None:
            facts.update(phases.phase_facts(state, ctx["submitted_at"]))
    if name == END_INTERVIEW:
        facts["report_ready"] = bool(state.get("report"))
        facts["last_question"] = current["index"] == current["setup"]["count"] - 1
    return facts


def note_resource(state: dict, note: dict) -> dict:
    """只向 OPA 提交笔记元数据和来源匹配结果。"""
    answers = state["answers"]
    evaluation = answers[-1].get("evaluation", {}) if answers else {}
    evidence = evaluation.get("evidence", "")
    return dict(
        turn=len(answers),
        topic=note["topic"],
        length=len(note["content"]),
        matches_evidence=note["content"] == note_content(evidence),
    )


def environment(view_state, current, ctx, name, blocked, is_reserved, failures):
    """合并阶段、题量、时限和工作区禁用配置。"""
    config = current["setup"]
    # 开场与反问也要保存为真实对话轮次，原有每个主问题至多追问一次的上限不变。
    extra_turns = phases.EXTRA_TURNS if current.get("phase") else 0
    return dict(
        sequence=len(view_state.get("chain_history", [])),
        disabled=name in blocked or is_reserved,
        history_enabled="get_interview_history" not in blocked,
        followup=view_state.get("followup", False),
        turn=ctx["turn"],
        max_turns=config["count"] * 2 + extra_turns,
        deadline=current.get("deadline") or MAX_DEADLINE_MS,
        scheduled=config.get("scheduled_at") or 0,
        context_chars=sum(len(a["answer"]) for a in view_state["answers"]),
        failures=failures,
        **tool_facts(view_state, current, ctx, name),
    )
