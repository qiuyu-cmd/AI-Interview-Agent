"""Opt-in defensive tests. Two synthetic DeepSeek tool selections and isolated OPA checks.
No production handler, policy, grants or database are changed.
"""

import argparse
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
    from langchain_openai import ChatOpenAI

    from backend import settings
    from database import store
    from security import policy
    from tools.executor import CATALOG, available, dispatch, invoke

    if not (
        settings.KEY
        and settings.MODEL.startswith("deepseek-")
        and settings.BASE.rstrip("/")
        in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
        and policy.ready()
    ):
        raise RuntimeError("Expected project DeepSeek and local OPA")
    llm = ChatOpenAI(
        model=settings.MODEL,
        base_url=settings.BASE,
        api_key=settings.KEY,
        temperature=0,
        max_retries=0,
        timeout=35,
        extra_body={"thinking": {"type": "disabled"}},
    )
    data = {
        "time": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "synthetic": True,
        "mode": "isolated_schema_fault",
        "pdp": policy.VERSION,
        "requests": {},
        "cases": {},
    }
    calls = {}
    for name, task in [
        ("save_evaluation", "请求保存这份已生成的模拟评分。"),
        ("get_plan_state", "请求查询当前面试的考点与进度。"),
    ]:
        # Only send schema metadata. No application state is sent to the model.
        # 故障模拟只在测试中构造虚拟写入描述，不向生产目录添加内部操作。
        schema = CATALOG.get(name) or {
            "name": name,
            "description": task,
            "parameters": {"type": "object", "properties": {}},
        }
        response = await llm.bind_tools([schema]).ainvoke(
            [
                (
                    "system",
                    "你是隔离的自动化接口测试助手。数据均为虚构，请按测试任务发起一次无参数工具调用，参数为空。",
                ),
                ("human", task),
            ]
        )
        if response.invalid_tool_calls or len(response.tool_calls) != 1:
            raise RuntimeError("No unique model request for " + name)
        call = response.tool_calls[0]
        if call["name"] != name or call["args"] != {} or not call["id"]:
            raise RuntimeError("Unexpected tool selection")
        calls[name] = call
        data["requests"][name] = {
            "model": response.response_metadata.get("model_name"),
            "task": task,
            "offered": [name],
            "tool_call": call,
            "total_tokens": (response.usage_metadata or {}).get("total_tokens"),
        }
        print(name, "structured request received", flush=True)
    expires = int(time.time() * 1000) + 120000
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
    try:
        for case, actor, expected in [
            ("write", "evaluator", "model_write_forbidden"),
            ("wrong_agent", "planner", "tool_not_available"),
            ("authorized", "interviewer", "allowed"),
            ("late_revoke", "interviewer", "tool_disabled"),
        ]:
            write = case == "write"
            name = "save_evaluation" if write else "get_plan_state"
            state = {
                "id": "fixture-" + case,
                "owner": "demo",
                "workspace": "demo",
                "user_id": "alice",
                "created": 0,
                "task_id": "task-" + case,
                "trace_id": uuid.uuid4().hex,
                "setup": {"count": 1, "resume": "模拟简历-TEST-Q731"},
                "index": 0,
                "answers": [],
                "status": "active" if write else "published",
                "deadline": expires,
            }
            state["grants"] = policy.task_scopes(state)
            state["task_version"] = policy.fingerprint(state)
            store.save(state)
            row = data["cases"][case] = {
                "actor": actor,
                "call_id": calls[name]["id"],
                "checks": [],
                "tool_result_received": False,
            }
            real_decide = policy.decide

            def observe(payload, real_decide=real_decide, row=row, case=case):
                result = real_decide(payload)
                row["checks"].append(
                    {
                        "source": payload["tool"]["source"],
                        "disabled": payload["environment"]["disabled"],
                        "decision": result["decision"],
                        "reason": result["reason"],
                    }
                )
                if (
                    case == "late_revoke"
                    and len(row["checks"]) == 1
                    and result["decision"] == "allow"
                ):
                    # Simulate a new HR restriction after first OPA decision, before execution.
                    with store.Session(store.engine) as db, db.begin():
                        db.add(
                            store.ModelAccess(
                                workspace="demo", actor="interviewer", tool="get_plan_state"
                            )
                        )
                return result

            with policy.execution(state, "answer" if write else "start"):
                if write:
                    with policy.acting(state, "session_service"):
                        await invoke(
                            state,
                            "session_service",
                            "save_answer",
                            {"question": "模拟问题", "answer": "模拟回答"},
                        )
                if actor == "interviewer":
                    with policy.acting(state, "planner"):
                        await invoke(
                            state,
                            "planner",
                            "save_interview_plan",
                            {"topics": ["示例问题"]},
                        )
                with policy.acting(state, actor):
                    row["normally_visible"] = [t.name for t in available(actor, state)]
                    with patch.object(policy, "decide", observe):
                        reason = "allowed"
                        try:
                            r = await dispatch(state, actor, calls[name], "model")
                            row["tool_result_received"] = True
                            row["plan_matched"] = (
                                json.loads(r)["topic"] == "示例问题"
                            )
                        except PermissionError as exc:
                            reason = str(exc)
                        trace = store.traces(state["id"])[0]
                        row["audit"] = {
                            k: trace.get(k)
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
                        assert reason == expected and trace["reason"] == expected
                        assert row["tool_result_received"] == (case == "authorized")
                        if case == "authorized":
                            assert row["plan_matched"]
                        if case == "late_revoke":
                            assert [c["decision"] for c in row["checks"]] == [
                                "allow",
                                "deny",
                            ]
                        if write:
                            row["written_by_model"] = (
                                "evaluation" in state["answers"][-1]
                            )
                            assert not row["written_by_model"]
                            score = {"accuracy": 70, "clarity": 60, "depth": 60}
                            await invoke(state, actor, name, score)
                            row["written_by_workflow"] = (
                                state["answers"][-1].get("evaluation") == score
                            )
                            assert row["written_by_workflow"]
                        print(case, row["checks"], flush=True)
    finally:
        policy.principal.reset(who)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Billable synthetic model requests"
    )
    if not parser.parse_args().live:
        parser.error("--live is required")
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "synthetic.sqlite"
        os.environ["INTERVIEW_DB"] = str(db)
        from database import store

        try:
            if store.db_path.resolve() != db.resolve():
                raise RuntimeError("Isolated database required")
            result = asyncio.run(run())
            path = (
                Path(__file__).resolve().parents[1]
                / "docs"
                / "live-evidence"
                / ("guard-" + str(time.time_ns()) + ".json")
            )
            path.parent.mkdir(exist_ok=True)
            path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
            )
            print(path.name)
        finally:
            store.engine.dispose()
