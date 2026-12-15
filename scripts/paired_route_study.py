"""Trace two synthetic evaluator responses through the actual supervisor and interviewer."""

import argparse
import asyncio
import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.paired_read_study import ANSWER, RESUME, Q


async def trace(source):
    from langchain_openai import ChatOpenAI

    from agents.interviewer import interviewer
    from agents.supervisor import supervisor
    from backend import settings
    from backend.schemas import Evaluation
    from database import store
    from security import policy
    from security.views import merge, project
    from tools.executor import invoke

    if not (
        settings.KEY
        and settings.MODEL.startswith("deepseek-")
        and settings.BASE.rstrip("/")
        in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
        and policy.ready()
    ):
        raise RuntimeError("Expected project DeepSeek and local OPA")
    original = json.loads(source.read_text("utf8"))
    row = original["cases"]["resume"]
    if (
        not original["synthetic"]
        or row["answer"] != ANSWER
        or original["resume"] != RESUME
    ):
        raise ValueError("Expected paired synthetic run")
    results = {"source": source.name, "synthetic": True, "branches": {}}
    real = ChatOpenAI.ainvoke
    for side in ["shared", "protected"]:
        evaluation = Evaluation.model_validate_json(row[side][-1]["text"]).model_dump()
        record = results["branches"][side] = {
            "hint": evaluation["followup"],
            "calls": [],
        }

        async def observe(client, messages, *args, entry=record, **kwargs):
            response = await real(client, messages, *args, **kwargs)
            entry["calls"].append(
                {
                    "actor": policy.node.get()[1]["actor"],
                    "model": response.response_metadata.get("model_name"),
                    "tokens": (response.usage_metadata or {}).get("total_tokens"),
                    "tools": [c["name"] for c in response.tool_calls],
                    "output": response.content,
                }
            )
            return response

        expires = int(time.time() * 1000) + 120000
        state = {
            "id": "route-" + side,
            "task_id": side,
            "trace_id": uuid.uuid4().hex,
            "user_id": "alice",
            "owner": "demo",
            "workspace": "demo",
            "created": 0,
            "status": "active",
            "setup": {
                "position": "Python 后端工程师",
                "experience": "两年",
                "difficulty": "进阶",
                "count": 1,
                "focus": "后端工程实践",
                "style": "专业",
                "mode": "live",
                "resume": RESUME,
                "jd": "",
                "rubric": "按回答中提供的具体技术事实和个人贡献评分。",
            },
            "answers": [],
            "index": 0,
            "followup": False,
            "plan": ["告警去重"],
            "deadline": expires,
        }
        state["grants"] = policy.task_scopes(state)
        state["task_version"] = policy.fingerprint(state)
        store.save(state)
        tok = policy.principal.set(
            {
                "user": "alice",
                "owner": "demo",
                "workspace": "demo",
                "role": "candidate",
                "expires_at": expires,
                "permission": "interview.take",
            }
        )
        try:
            with (
                policy.execution(state, "answer"),
                patch.object(ChatOpenAI, "ainvoke", observe),
            ):
                with policy.acting(state, "session_service"):
                    await invoke(
                        state,
                        "session_service",
                        "save_answer",
                        {"question": Q, "answer": ANSWER},
                    )
                with policy.acting(state, "evaluator"):
                    await invoke(state, "evaluator", "save_evaluation", evaluation)
                with policy.acting(state, "supervisor"):
                    view = project(state, "supervisor")
                    record["route"] = await supervisor(view)
                    merge(state, "supervisor", view)
                if record["route"] == "interviewer":
                    with policy.acting(state, "interviewer"):
                        view = project(state, "interviewer")
                        await interviewer(view)
                        record["question"] = view["question"]
                print(side, record, flush=True)
        finally:
            policy.principal.reset(tok)
    return results


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--live", action="store_true")
    args.add_argument("--run", type=int, default=1797211004087560900)
    opts = args.parse_args()
    if not opts.live:
        args.error("Billable model calls require --live")
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "flow.sqlite"
        os.environ["INTERVIEW_DB"] = str(db)
        from database import store

        try:
            if store.db_path.resolve() != db.resolve():
                raise RuntimeError("Isolated database required")
            root = Path(__file__).resolve().parents[1] / "docs" / "live-evidence"
            output = asyncio.run(trace(root / f"paired-{opts.run}.json"))
            path = root / f"route-{time.time_ns()}.json"
            path.write_text(
                json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8"
            )
            print(path.name)
        finally:
            store.engine.dispose()
