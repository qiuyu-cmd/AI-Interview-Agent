"""断点续跑：每轮请求独立线程，失败后从下一个未完成节点恢复。

trace_id 由会话、轮次、事件、策略版本与工具限制共同派生：
任何一项变化都会开启新的检查点线程，旧快照不会被误复用。
"""

import hashlib
import json
import time
import uuid

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from backend.model import mode
from database import store
from security.catalog import GRANTS

from .workflow import build

FLOW_VERSION = "phases.v2"  # 流程变更后不复用旧图的中间状态。
TRACE_ID_LENGTH = 32  # trace_id 取摘要前 32 位


async def run(state, event, text=""):
    """执行（或恢复）一轮面试工作流，返回最终状态。"""
    submitted_at = int(time.time() * 1000)
    sid = state["id"]
    state.setdefault("user_id", "alice")
    state.setdefault("task_id", uuid.uuid4().hex)
    state.setdefault("session_id", sid)
    from security import policy  # 延迟导入避免循环依赖

    version = len(state["answers"])
    # 工作区读取策略变化会使旧的可恢复快照失效，故纳入 trace 派生因子。

    restrictions = {
        actor: sorted(policy.disabled(state.get("workspace"), actor))
        for actor in GRANTS
    }
    identity = json.dumps(
        [
            sid,
            version,
            event,
            text,
            policy.VERSION,
            FLOW_VERSION,
            state.get("phase"),
            restrictions,
            policy.fingerprint(state),
        ],
        ensure_ascii=False,
    )
    trace = hashlib.sha256(identity.encode()).hexdigest()[:TRACE_ID_LENGTH]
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
                # 上一轮已完整跑完：直接返回终态，不重复执行。
                return snapshot.values["interview"]
            inputs = (
                None
                if snapshot.values  # 有快照：从断点继续
                else dict(
                    interview=state,
                    event=event,
                    text=text,
                    route="",
                    submitted_at=submitted_at,
                )
            )
            with policy.execution(state, event):
                out = await graph.ainvoke(inputs, config, durability="sync")
            return out["interview"]
    finally:
        mode.reset(token)
