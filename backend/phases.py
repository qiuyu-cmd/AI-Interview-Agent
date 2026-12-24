"""六阶段面试的服务端状态机。模型只提供追问建议，流转由工作流计算。"""

from enum import StrEnum


class Phase(StrEnum):
    """按面试顺序排列的阶段标识，持久化时保存字符串。"""

    OPENING = "opening"
    EXPERIENCE = "experience"
    SKILLS = "skills"
    BEHAVIORAL = "behavioral"
    QA = "qa"
    CLOSING = "closing"


ORDER = tuple(Phase)
CORE = ORDER[1:4]
MIN_TOPICS = len(CORE)
EXTRA_TURNS = 2  # 开场自述和候选人提问各一轮，不参与评分。
MS_PER_MINUTE = 60_000
SKIP = "（跳过）"
LABELS = {
    Phase.OPENING: "破冰开场",
    Phase.EXPERIENCE: "经历深挖",
    Phase.SKILLS: "岗位能力",
    Phase.BEHAVIORAL: "行为面试",
    Phase.QA: "候选人提问",
    Phase.CLOSING: "结束致谢",
}
# 整场时长按阶段分配。收尾自动完成，不占候选人的作答时间。
TIME_PERCENT = {
    Phase.OPENING: 10,
    Phase.EXPERIENCE: 30,
    Phase.SKILLS: 30,
    Phase.BEHAVIORAL: 20,
    Phase.QA: 10,
}
INSTRUCTIONS = {
    Phase.EXPERIENCE: "围绕候选人的真实项目，追问个人职责、关键决策或可核实的结果。",
    Phase.SKILLS: "围绕目标岗位提出具体的专业问题，考察解决方案和取舍。",
    Phase.BEHAVIORAL: "用 STAR 方法请候选人举出具体经历，关注情境、任务、行动和结果。",
}
DIALOGUE = {
    Phase.OPENING: "你好，欢迎参加面试。请先简单介绍一下自己和最近的工作或学习经历。",
    Phase.QA: "我的问题问完了。你有什么想了解的吗？可以提一个问题，也可以直接说没有。",
}
THANKS = "感谢你今天的分享，面试到这里就结束了。祝你一切顺利！"
EXAMPLES = {
    Phase.EXPERIENCE: (
        "请介绍一个与应聘岗位相关的项目。你具体负责什么？",
        "这个项目里最难的一次决策是什么？你如何验证效果？",
        "如果重新做这个项目，你会调整哪个环节？",
    ),
    Phase.SKILLS: (
        "面对一项不熟悉的岗位任务，你会怎样拆解问题并验证方案？",
        "当交付速度和质量发生冲突时，你如何评估技术或业务风险？",
        "如何定位一次交付结果未达到预期的原因？",
    ),
    Phase.BEHAVIORAL: (
        "请讲一次与同事意见不一致的经历。你做了什么，结果如何？",
        "请举例说明你在时间很紧的情况下如何协调资源并完成任务。",
        "请讲一次主动承担责任的经历，最后给团队带来了什么变化？",
    ),
}


def topic_phases(count: int) -> list[Phase]:
    """将主问题均分到三个考察阶段，余数按阶段顺序分配。"""
    if count < MIN_TOPICS:
        return []
    base, remainder = divmod(count, len(CORE))
    return [
        phase
        for index, phase in enumerate(CORE)
        for _ in range(base + int(index < remainder))
    ]


def example_topics(count: int) -> list[str]:
    """为本地演练及模型缺少的考点提供对应阶段的示例。"""
    layout = topic_phases(count)
    return [
        EXAMPLES[phase][layout[:index].count(phase)]
        for index, phase in enumerate(layout)
    ]


def begin(state: dict) -> None:
    """只在新任务完成规划时初始化，已在进行中的旧场次沿用原流程。"""
    count = state["setup"]["count"]
    if count < MIN_TOPICS:
        return
    if len(state["plan"]) != count or "phase" in state:
        raise ValueError("invalid_phase_plan")
    state["phase"] = Phase.OPENING.value
    state["phase_history"] = []
    state["phase_started_at"] = None


def mark_ready(state: dict, now_ms: int) -> None:
    """从阶段首个问题准备完毕时开始计时，排除上阶段生成下一题的耗时。"""
    if state.get("phase") and state.get("phase_started_at") is None:
        state["phase_started_at"] = now_ms


def _indices(state: dict) -> list[int]:
    phase = Phase(state["phase"])
    layout = topic_phases(state["setup"]["count"])
    return [index for index, item in enumerate(layout) if item == phase]


def _coverage(state: dict) -> tuple[int, int]:
    phase = Phase(state["phase"])
    if phase not in CORE:
        return 0, 0
    # 同一考点的追问不能重复计数，跳过保留记录但不算已覆盖。
    answered = {
        row["index"]
        for row in state["answers"]
        if row.get("phase") == phase and row["answer"] != SKIP
    }
    indices = _indices(state)
    return len(answered.intersection(indices)), len(indices)


def _limit_ms(state: dict) -> int:
    total = state["setup"]["duration"] * MS_PER_MINUTE
    return total * TIME_PERCENT.get(Phase(state["phase"]), 0) // 100


def timed_out(state: dict, now_ms: int) -> bool:
    """在提交时判断阶段是否到时，避免评估模型的等待时间改变本轮决策。"""
    start = state.get("phase_started_at")
    return start is not None and now_ms - start >= _limit_ms(state)


def progress(state: dict) -> dict:
    """生成不含未来考点、评分或原始输入的进度视图。"""
    phase = Phase(state["phase"])
    covered, total = _coverage(state)
    result = {
        "name": phase.value,
        "label": LABELS[phase],
        "step": ORDER.index(phase) + 1,
        "started_at": state.get("phase_started_at"),
        "limit_ms": _limit_ms(state),
    }
    result.update(
        covered=covered, total=total, coverage=covered / total if total else None
    )
    return result


def _exit_record(state: dict, reason: str, now_ms: int) -> dict:
    phase = Phase(state["phase"])
    history = state["phase_history"]
    expected = ORDER[: ORDER.index(phase)]
    if phase == Phase.CLOSING or [item["name"] for item in history] != list(expected):
        raise ValueError("invalid_phase_order")
    start = state["phase_started_at"]
    previous = progress(state)
    previous.update(reason=reason, elapsed_ms=max(0, now_ms - start))
    return previous


def _reset_stage(state: dict, previous: dict) -> None:
    state["phase_history"].append(previous)
    state["followup"] = False
    state["phase_started_at"] = None


def successor(phase: str) -> str:
    """只从服务端顺序表选取相邻后继，终态没有后继。"""
    current = Phase(phase)
    if current == Phase.CLOSING:
        raise PermissionError("already_closed")
    return ORDER[ORDER.index(current) + 1].value


def phase_facts(state: dict, submitted_at: int) -> dict:
    """供策略判断阶段是否可结束，不向 OPA 传递面试正文和评分。"""
    # indices 是本阶段计划中的全部考点。visited 包括跳过的题目，追问按原题号去重。
    indices = set(_indices(state))
    visited = {
        row["index"] for row in state["answers"] if row.get("phase") == state["phase"]
    }
    # covered 只统计实际作答的考点。即使 covered < total，也可能已经没有题可问。
    covered, total = _coverage(state)
    return dict(
        next_phase=successor(state["phase"]),  # 服务端给出唯一后继，主控不能指定跳转目标。
        phase_expired=timed_out(state, submitted_at),  # 使用提交时间，不把评分耗时算进去。
        covered=covered,
        total=total,
        exhausted=bool(indices) and indices == visited,
    )


def prepare_transition(state: dict, wants_followup: bool, now_ms: int) -> dict | None:
    """处理已保存的一轮回答，只允许留在当前阶段或进入唯一合法后继。"""
    phase = Phase(state["phase"])
    answer = state["answers"][-1]
    if (
        phase == Phase.CLOSING
        or answer.get("phase") != phase
        or answer["followup"] != state["followup"]
    ):
        raise ValueError("invalid_phase_answer")
    is_expired = timed_out(state, now_ms)
    reason = "timeout" if is_expired else "completed"
    if phase in CORE:
        indices = _indices(state)
        index = state["index"]
        if index not in indices or index != answer["index"]:
            raise ValueError("invalid_phase_index")
        can_followup = not state["followup"] and answer["answer"] != SKIP
        if not is_expired and wants_followup and can_followup:
            state["followup"] = True
            return None
        if not is_expired and index < indices[-1]:
            state.update(index=index + 1, followup=False)
            return None
        if not is_expired:
            covered, total = _coverage(state)
            reason = "covered" if covered == total else "exhausted"
    return _exit_record(state, reason, now_ms)


def complete_transition(state: dict, previous: dict) -> str:
    """授权工具成功切换阶段之后，登记耗时并准备下个问题。"""
    next_phase = Phase(state["phase"])
    if next_phase != successor(previous["name"]):
        raise PermissionError("invalid_phase_transition")
    _reset_stage(state, previous)
    if next_phase in CORE:
        state["index"] = _indices(state)[0]
    if next_phase == Phase.CLOSING:
        state["closing_message"] = _reply(
            state["answers"][-1]["answer"], state["setup"]
        )
        return "reporter"
    return "interviewer"


def finish_early(state: dict, now_ms: int) -> None:
    """仅响应服务端结束事件，保留中止原因，不伪造未经历的阶段。"""
    if not state.get("phase"):
        return
    is_expired = now_ms >= state["deadline"]
    reason = "deadline" if is_expired else "manual_end"
    _reset_stage(state, _exit_record(state, reason, now_ms))
    state["phase"] = Phase.CLOSING.value
    state["closing_message"] = THANKS


def _reply(question: str, setup: dict) -> str:
    """只答复已向候选人公开的事实，未确认的招聘事项交由 HR 解答。"""
    question = question.strip().rstrip("。！.!？?")
    if question in {SKIP, "没有", "没有了", "没问题", "暂时没有", "没有问题"}:
        return THANKS
    if "时长" in question or ("多久" in question and "面试" in question):
        reply = f"本次面试安排了{setup['duration']}分钟。"
    elif "几道题" in question or "题量" in question:
        reply = f"本次面试共安排了{setup['count']}道主问题。"
    elif "什么岗位" in question or "岗位名称" in question:
        reply = f"本次面试的岗位是{setup['position']}。"
    else:
        reply = "这个问题需要由招聘团队确认，建议你向 HR 咨询。"
    return reply + THANKS
