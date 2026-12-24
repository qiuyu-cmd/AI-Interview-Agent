"""LangGraph 工作流装配：节点注册、路由边与代理包装器。

拓扑：
    start  → planner → interviewer → END
    answer → accept → evaluator → supervisor → {interviewer | reporter → finish}
    end    → reporter → finish → END

每个代理节点执行时都绑定 policy.acting 委托链，并落审计日志。
"""

import time

from langgraph.graph import END
from langgraph.graph import START
from langgraph.graph import StateGraph

from agents.evaluator import evaluator
from agents.interviewer import interviewer
from agents.planner import planner
from agents.reporter import reporter
from agents.supervisor import supervisor
from backend import operations
from backend import phases
from backend.model import request_action
from database.store import log
from security.policy import acting
from security.policy import latest
from security.views import merge
from security.views import project
from tools.executor import invoke
from tools.registry import ADVANCE_PHASE
from tools.registry import END_INTERVIEW

from .state import Flow


def build(checkpointer):
    """编译面试工作流图。checkpointer 用于断点续跑。"""
    graph = StateGraph(Flow)

    async def accept(flow):
        """候选人提交答案：以 session_service 身份写入问答记录。"""
        state = flow["interview"]
        with acting(state, "session_service"):
            operations.save_answer(
                state,
                dict(
                    index=state["index"],
                    followup=state["followup"],
                    question=state["question"],
                    answer=flow["text"],
                ),
            )
        return {"interview": state}

    graph.add_node("accept", accept)

    async def finish(flow):
        """报告已完成后，由会话服务经统一授权关闭面试。"""
        state = flow["interview"]
        with acting(state, "session_service"):
            if not await request_action(state, "session_service", END_INTERVIEW):
                await invoke(state, "session_service", END_INTERVIEW)
            if flow["event"] == "end":
                phases.finish_early(state, flow["submitted_at"])
        return {"interview": state}

    graph.add_node("finish", finish)

    def wrap(name, fn):
        """把代理函数包装成图节点：绑定委托上下文、投影视图、落审计。"""

        async def node(flow):
            state = flow["interview"]
            start = time.perf_counter()
            status = "error"
            latest.set(None)
            try:
                with acting(state, name, submitted_at=flow["submitted_at"]):
                    view = project(state, name)  # 按角色裁剪可见字段
                    if name == "supervisor" and state.get("phase"):
                        # 模型只建议是否追问，阶段、题号和下一节点由服务端计算。
                        submitted_at = flow["submitted_at"]
                        wants_followup = False
                        if not phases.timed_out(state, submitted_at):
                            wants_followup = await fn(view) == "followup"
                        previous = phases.prepare_transition(
                            state, wants_followup, submitted_at
                        )
                        route = "interviewer"
                        if previous is not None:
                            if not await request_action(state, name, ADVANCE_PHASE):
                                await invoke(state, name, ADVANCE_PHASE)
                            route = phases.complete_transition(state, previous)
                    else:
                        route = await fn(view)
                        merge(state, name, view)
                        if name == "planner":
                            phases.begin(state)
                status = "ok"
                return {"interview": state, "route": route or ""}
            finally:
                log(state, "agent", name, name, status, start, outcome=latest.get())

        return node

    for fn in (planner, interviewer, evaluator, supervisor, reporter):
        graph.add_node(fn.__name__, wrap(fn.__name__, fn))

    # 按事件类型分发到不同入口节点。
    graph.add_conditional_edges(
        START,
        lambda f: f["event"],
        {"start": "planner", "answer": "accept", "end": "reporter"},
    )
    graph.add_edge("planner", "interviewer")
    graph.add_edge("accept", "evaluator")
    graph.add_edge("evaluator", "supervisor")
    # 完整面试由状态机决定下一节点，快速演练沿用主控的路由。
    graph.add_conditional_edges(
        "supervisor",
        lambda f: f["route"],
        {"reporter": "reporter", "interviewer": "interviewer"},
    )
    graph.add_edge("interviewer", END)
    graph.add_edge("reporter", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
