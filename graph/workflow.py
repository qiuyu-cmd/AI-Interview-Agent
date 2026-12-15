"""LangGraph 工作流装配：节点注册、路由边与代理包装器。

拓扑：
    start  → planner → interviewer → END
    answer → accept → evaluator → supervisor → {interviewer | reporter}
    end    → reporter → END

每个代理节点执行时都绑定 policy.acting 委托链，并落审计日志。
"""

import time

from langgraph.graph import END, START, StateGraph

from agents.evaluator import evaluator
from agents.interviewer import interviewer
from agents.planner import planner
from agents.reporter import reporter
from agents.supervisor import supervisor
from database.store import log
from security.policy import acting, latest
from security.views import merge, project
from tools.executor import invoke

from .state import Flow


def build(checkpointer):
    """编译面试工作流图。checkpointer 用于断点续跑。"""
    graph = StateGraph(Flow)

    async def accept(flow):
        """候选人提交答案：以 session_service 身份写入问答记录。"""
        state = flow["interview"]
        with acting(state, "session_service"):
            await invoke(
                state,
                "session_service",
                "save_answer",
                dict(
                    index=state["index"],
                    followup=state["followup"],
                    question=state["question"],
                    answer=flow["text"],
                ),
            )
        return {"interview": state}

    graph.add_node("accept", accept)

    def wrap(name, fn):
        """把代理函数包装成图节点：绑定委托上下文、投影视图、落审计。"""

        async def node(flow):
            state = flow["interview"]
            start = time.perf_counter()
            status = "error"
            latest.set(None)
            try:
                with acting(state, name):
                    view = project(state, name)  # 按角色裁剪可见字段
                    route = await fn(view)
                    merge(state, name, view)  # 只回写该节点可写的字段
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
    # 督导决定追问（回 interviewer）或结束（进 reporter）。
    graph.add_conditional_edges(
        "supervisor",
        lambda f: f["route"],
        {"reporter": "reporter", "interviewer": "interviewer"},
    )
    graph.add_edge("interviewer", END)
    graph.add_edge("reporter", END)
    return graph.compile(checkpointer=checkpointer)
