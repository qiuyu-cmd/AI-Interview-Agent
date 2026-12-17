"""HTTP 与 LiveKit 任务共用的应用服务层：启动、推进、状态投影。"""

import asyncio
import time

from backend import phases
from database import store
from graph.checkpoint import run

# 单轮工作流的最长执行时间（秒）；超时视为失败。
RUN_TIMEOUT_SECONDS = 115

# 候选人可见的状态字段。报告、评分标准、历史评估绝不外泄。
CANDIDATE_FIELDS = (
    "id",
    "status",
    "created",
    "started_at",
    "deadline",
    "index",
    "followup",
    "candidate_name",
)
CANDIDATE_SETUP_FIELDS = ("position", "count", "mode", "duration", "scheduled_at")
ANSWER_FIELDS = ("question", "answer", "index", "followup", "phase")


def public(state):
    """面向候选人的显式字段投影；只暴露进行中必需的信息。"""
    out = {k: state[k] for k in CANDIDATE_FIELDS if k in state}
    out["setup"] = {
        k: state["setup"][k] for k in CANDIDATE_SETUP_FIELDS if k in state["setup"]
    }
    if state.get("phase"):
        out["phase"] = phases.progress(state)
        if state["status"] == "done":
            out["closing_message"] = state["closing_message"]
    if state["status"] == "active":
        out["question"] = state["question"]
        out["answers"] = [
            {key: row[key] for key in ANSWER_FIELDS if key in row}
            for row in state["answers"]
        ]
    return out


def expired(state):
    """面试是否已过截止时间。"""
    deadline = state.get("deadline")
    return bool(deadline and int(time.time() * 1000) >= deadline)


async def start(sid, owner):
    """启动一场已发布的面试；过期未开始的直接收尾。"""
    lease = store.claim(sid)
    try:
        state = store.load(sid, owner)
        if not state:
            raise store.Conflict("未找到分配的任务")
        if state["status"] == "active":
            if expired(state):
                # 已过期：强制走 end 事件收尾，不再继续答题。
                final = await asyncio.wait_for(run(state, "end"), RUN_TIMEOUT_SECONDS)
                phases.mark_ready(final, int(time.time() * 1000))
                store.save(final, len(state["answers"]) + 1, lease)
                return final
            return state
        if state["status"] != "published":
            raise store.Conflict("此面试已完成")
        scheduled_at = state["setup"].get("scheduled_at") or 0
        if scheduled_at > time.time() * 1000:
            raise store.Conflict("还未到开始时间")
        state = await asyncio.wait_for(run(state, "start"), RUN_TIMEOUT_SECONDS)
        state["started_at"] = int(time.time() * 1000)
        phases.mark_ready(state, state["started_at"])
        state["deadline"] = state["started_at"] + state["setup"]["duration"] * 60_000
        store.save(state, 0, lease)
        return state
    finally:
        store.release(sid, lease)


async def advance(sid, owner, answer=None, *, room=None):
    """推进一轮：有答案则答题，无答案则结束。

    乐观锁期望版本 = 当前轮数 +（已开始 ? 1 : 0），与 save 的语义对齐。
    """
    lease = store.claim(sid)
    try:
        state = store.by_room(room) if room else store.load(sid, owner)
        if not state or state["id"] != sid or state["owner"] != owner:
            raise store.Conflict("会话已失效")
        if state["status"] == "published":
            raise store.Conflict("面试尚未开始")
        if expired(state):
            answer = None  # 过期后不再接受新答案，转为收尾
        turn = len(state["answers"])
        if answer and answer.turn != turn:
            raise store.Conflict("本轮已处理，请重新加载面试")
        if state["status"] == "done":
            return state
        text = answer.answer if answer else ""
        event = "answer" if answer else "end"
        final = await asyncio.wait_for(run(state, event, text), RUN_TIMEOUT_SECONDS)
        phases.mark_ready(final, int(time.time() * 1000))
        expected_version = turn + int("started_at" in state)
        store.save(final, expected_version, lease, room)
        return final
    finally:
        store.release(sid, lease)
