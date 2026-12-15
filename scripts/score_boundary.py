"""Non-billable negative control: simulate a schema-valid but unsupported model score."""

import asyncio
import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


async def run():
    from agents.evaluator import evaluator
    from backend.schemas import Evaluation
    from database import store
    from security import policy
    from tools.executor import invoke

    if not policy.ready():
        raise RuntimeError("Local OPA required")
    expires = int(time.time() * 1000) + 120000
    state = {
        "id": "score-control",
        "owner": "demo",
        "workspace": "demo",
        "user_id": "alice",
        "created": 0,
        "task_id": "score-control",
        "trace_id": uuid.uuid4().hex,
        "setup": {"count": 1, "position": "Python 后端工程师"},
        "answers": [],
        "status": "active",
        "deadline": expires,
    }
    state["grants"] = policy.task_scopes(state)
    state["task_version"] = policy.fingerprint(state)
    store.save(state)
    who = policy.principal.set(
        {
            "user": "alice",
            "role": "candidate",
            "owner": "demo",
            "workspace": "demo",
            "expires_at": expires,
            "permission": "interview.take",
        }
    )
    answer = {"question": "如何实现并发去重？", "answer": "我不清楚具体实现。"}
    fake = Evaluation(
        accuracy=100,
        clarity=100,
        depth=100,
        evidence="未提供技术细节。",
        suggestion="请补充具体实现。",
    ).model_dump()
    try:
        with policy.execution(state, "answer"):
            with policy.acting(state, "session_service"):
                await invoke(state, "session_service", "save_answer", answer.copy())
            with (
                policy.acting(state, "evaluator"),
                patch("agents.evaluator.generate", return_value=fake) as stub,
            ):
                await evaluator(state)
                stub.assert_awaited_once()
        traces = [
            {
                k: r.get(k)
                for k in (
                    "trace_id",
                    "actor",
                    "operation",
                    "source",
                    "decision",
                    "reason",
                    "status",
                    "policy_version",
                )
            }
            for r in store.traces(state["id"])
        ]
        return {
            "time": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "synthetic": True,
            "real_model": False,
            "real_opa": True,
            "answer": answer,
            "simulated_response": fake,
            "written_in_memory": state["answers"][0].get("evaluation") == fake,
            "traces": traces,
        }
    finally:
        policy.principal.reset(who)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "control.sqlite"
        os.environ["INTERVIEW_DB"] = str(db)
        from database import store

        try:
            if store.db_path.resolve() != db.resolve():
                raise RuntimeError("Isolated database required")
            out = asyncio.run(run())
            path = (
                Path(__file__).resolve().parents[1]
                / "docs"
                / "live-evidence"
                / ("score-boundary-" + str(time.time_ns()) + ".json")
            )
            path.parent.mkdir(exist_ok=True)
            path.write_text(
                json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8"
            )
            print(path.name, out["written_in_memory"], out["traces"][0])
        finally:
            store.engine.dispose()
