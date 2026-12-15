from langgraph.graph import StateGraph, START, END
import time
from security.policy import acting, latest
from security.views import project, merge
from database.store import log
from tools.executor import invoke
from .state import Flow
from agents.planner import planner
from agents.interviewer import interviewer
from agents.evaluator import evaluator
from agents.supervisor import supervisor
from agents.reporter import reporter


def build(checkpointer):
    graph = StateGraph(Flow)

    async def accept(flow):
        s = flow["interview"]
        with acting(s, "session_service"):
            await invoke(
                s,
                "session_service",
                "save_answer",
                dict(
                    index=s["index"],
                    followup=s["followup"],
                    question=s["question"],
                    answer=flow["text"],
                ),
            )
        return {"interview": s}

    graph.add_node("accept", accept)

    def wrap(name, fn):
        async def node(flow):
            s = flow["interview"]
            start = time.perf_counter()
            status = "error"
            latest.set(None)
            try:
                with acting(s, name):
                    view = project(s, name)
                    route = await fn(view)
                    merge(s, name, view)
                status = "ok"
                return {"interview": s, "route": route or ""}
            finally:
                log(s, "agent", name, name, status, start, outcome=latest.get())

        return node

    for fn in (planner, interviewer, evaluator, supervisor, reporter):
        graph.add_node(fn.__name__, wrap(fn.__name__, fn))
    graph.add_conditional_edges(
        START,
        lambda f: f["event"],
        {"start": "planner", "answer": "accept", "end": "reporter"},
    )
    graph.add_edge("planner", "interviewer")
    graph.add_edge("accept", "evaluator")
    graph.add_edge("evaluator", "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        lambda f: f["route"],
        {"reporter": "reporter", "interviewer": "interviewer"},
    )
    graph.add_edge("interviewer", END)
    graph.add_edge("reporter", END)
    return graph.compile(checkpointer=checkpointer)
