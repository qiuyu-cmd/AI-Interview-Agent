"""Shared application service called by HTTP and LiveKit jobs."""

import time, asyncio
from database import store
from graph.checkpoint import run


def public(s):
    # Explicit candidate projection. Never expose a report, rubric, or past evaluations.
    out = {
        k: s[k]
        for k in (
            "id",
            "status",
            "created",
            "started_at",
            "deadline",
            "index",
            "followup",
            "candidate_name",
        )
        if k in s
    }
    out["setup"] = {
        k: s["setup"][k]
        for k in ("position", "count", "mode", "duration", "scheduled_at")
        if k in s["setup"]
    }
    if s["status"] == "active":
        out["question"] = s["question"]
        out["answers"] = [
            {k: a[k] for k in ("question", "answer", "index", "followup")}
            for a in s["answers"]
        ]
    return out


def expired(s):
    return bool(s.get("deadline") and int(time.time() * 1000) >= s["deadline"])


async def start(sid, owner):
    lease = store.claim(sid)
    try:
        s = store.load(sid, owner)
        if not s:
            raise store.Conflict("未找到分配的任务")
        if s["status"] == "active":
            if expired(s):
                state = await asyncio.wait_for(run(s, "end"), 115)
                store.save(state, len(s["answers"]) + 1, lease)
                return state
            return s
        if s["status"] != "published":
            raise store.Conflict("此面试已完成")
        if (s["setup"].get("scheduled_at") or 0) > time.time() * 1000:
            raise store.Conflict("还未到开始时间")
        s = await asyncio.wait_for(run(s, "start"), 115)
        s["started_at"] = int(time.time() * 1000)
        s["deadline"] = s["started_at"] + s["setup"]["duration"] * 60000
        store.save(s, 0, lease)
        return s
    finally:
        store.release(sid, lease)


async def advance(sid, owner, answer=None, *, room=None):
    lease = store.claim(sid)
    try:
        s = store.by_room(room) if room else store.load(sid, owner)
        if not s or s["id"] != sid or s["owner"] != owner:
            raise store.Conflict("会话已失效")
        if s["status"] == "published":
            raise store.Conflict("面试尚未开始")
        if expired(s):
            answer = None
        turn = len(s["answers"])
        if answer and answer.turn != turn:
            raise store.Conflict("本轮已处理，请重新加载面试")
        if s["status"] == "done":
            return s
        state = await asyncio.wait_for(
            run(s, "answer" if answer else "end", answer.answer if answer else ""), 115
        )
        store.save(state, turn + int("started_at" in s), lease, room)
        return state
    finally:
        store.release(sid, lease)
