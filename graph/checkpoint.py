"""Resume a failed turn at its next unfinished node, with one thread per request."""

import hashlib, json, uuid
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from database import store
from backend.model import mode
from .workflow import build


async def run(state, event, text=""):
    sid = state["id"]
    state.setdefault("user_id", "alice")
    state.setdefault("task_id", uuid.uuid4().hex)
    state.setdefault("session_id", sid)
    from security import policy

    version = len(state["answers"])
    # A change to the workspace read policy invalidates resumable graph snapshots.
    from tools.registry import TOOLS

    restrictions = {
        a: sorted(policy.disabled(state.get("workspace"), a)) for a in TOOLS
    }
    identity = json.dumps(
        [
            sid,
            version,
            event,
            text,
            policy.VERSION,
            restrictions,
            policy.fingerprint(state),
        ],
        ensure_ascii=False,
    )
    trace = hashlib.sha256(identity.encode()).hexdigest()[:32]
    state["trace_id"] = trace
    config = {"configurable": {"thread_id": f"{sid}:{trace}"}}
    token = mode.set(state["setup"]["mode"])
    try:
        async with AsyncSqliteSaver.from_conn_string(
            str(store.checkpoint_path)
        ) as saver:
            graph = build(saver)
            snapshot = await graph.aget_state(config)
            if snapshot.values and not snapshot.next:
                return snapshot.values["interview"]
            inputs = (
                None
                if snapshot.values
                else dict(interview=state, event=event, text=text, route="")
            )
            with policy.execution(state, event):
                out = await graph.ainvoke(inputs, config, durability="sync")
            return out["interview"]
    finally:
        mode.reset(token)
