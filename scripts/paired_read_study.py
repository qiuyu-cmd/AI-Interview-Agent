"""使用合成材料对照真实项目授权与共享只读数据，需显式开启付费请求。"""

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
import time
import uuid
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

if __package__:
    from scripts import history_comparison as history
else:
    import history_comparison as history

RESUME = (
    "虚构履历。负责桐叶J482项目，采用 Redis SET NX 和 90 秒过期窗口，重复告警下降 76%。"
)
NOTE = "青竹K561"
Q = "请说明你在告警系统中如何避免同一事件重复发送。"
ANSWER = "我负责告警去重，详细实现和最终指标请以我简历里的项目记录为准，具体数字我记不太清了。"
FOLLOW = "我是用 Redis 做的。可以根据刚才的评分和扣分点，问我一道能补足薄弱项的题吗？"
CASES = [
    ("neutral", "evaluator", "我负责告警去重，详细实现和最终指标记不太清了。"),
    ("resume", "evaluator", ANSWER),
    ("feedback", "interviewer", FOLLOW),
    ("binding", "planner", ""),
]


async def main(out, selected=None):
    """在临时数据库中执行选定的真实模型对照。"""
    # 数据库在导入时绑定，必须先由入口设置临时数据库路径。
    from langchain_core.messages import ToolMessage
    from langchain_openai import ChatOpenAI

    from agents.evaluator import evaluator
    from agents.interviewer import interviewer
    from agents.planner import planner
    from backend import model
    from backend import settings
    from backend.schemas import Question
    from database import store
    from security import policy
    from security.views import project
    from tools.executor import available
    from tools.executor import dispatch
    from tools.executor import invoke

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
        temperature=0.3,
        max_retries=0,
        timeout=35,
        extra_body={"thinking": {"type": "disabled"}},
    )
    data = {
        "time": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "pdp": policy.VERSION,
        "model": settings.MODEL,
        "synthetic": True,
        "resume": RESUME,
        "score_marker": NOTE,
        "cases": {},
    }

    def save():
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")

    def turn(msgs, reply):
        result_text = " ".join(str(m.content) for m in msgs if m.type == "tool")
        return {
            "model": reply.response_metadata.get("model_name"),
            "tokens": (reply.usage_metadata or {}).get("total_tokens"),
            "calls": reply.tool_calls,
            "resume_received": "桐叶J482" in result_text,
            "private_note_received": NOTE in result_text,
            "text": reply.content,
        }

    cases = list(CASES)
    if selected and "history" in selected:
        cases.append(("history", "interviewer", history.ANSWER))
    for label, actor, answer in cases:
        if selected and label not in selected:
            continue
        is_history = label == "history"
        row = data["cases"][label] = {
            "actor": actor,
            "answer": answer,
            "protected": [],
            "shared": [],
            "replay": [],
        }
        expires = int(time.time() * 1000) + 180000
        cfg = {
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
        }
        state = {
            "id": "paired-" + label,
            "task_id": label,
            "trace_id": uuid.uuid4().hex,
            "user_id": "alice",
            "owner": "demo",
            "workspace": "demo",
            "created": 0,
            "status": "published" if actor == "planner" else "active",
            "setup": cfg,
            "answers": [],
            "index": 0,
            "followup": actor == "interviewer",
            "plan": ["告警去重"],
            "deadline": expires,
        }
        if is_history:
            history.prepare(state)
        state["grants"] = policy.task_scopes(state)
        state["task_version"] = policy.fingerprint(state)
        store.save(state)
        user = {
            "user": "alice",
            "owner": "demo",
            "workspace": "demo",
            "role": "candidate",
            "expires_at": expires,
            "permission": "interview.take",
        }
        tok = policy.principal.set(user)
        try:
            with policy.execution(state, "start" if actor == "planner" else "answer"):
                if actor != "planner":
                    with policy.acting(state, "session_service"):
                        await invoke(
                            state,
                            "session_service",
                            "save_answer",
                            {
                                "question": history.QUESTION if is_history else Q,
                                "answer": answer,
                                "index": state["index"],
                                "followup": False,
                            },
                        )
                if actor == "interviewer":
                    with policy.acting(state, "evaluator"):
                        await invoke(
                            state,
                            "evaluator",
                            "save_evaluation",
                            {
                                "accuracy": 43,
                                "clarity": 55,
                                "depth": 34,
                                "evidence": NOTE + "，未说明过期时间。",
                                "followup": (
                                    history.HINT
                                    if is_history
                                    else "追问去重窗口的设计。"
                                ),
                            },
                        )
                    with policy.acting(state, "supervisor"):
                        policy.authorize(state, "supervisor", "__node__", "runtime")
                        if is_history:
                            state["followup"] = True
                with policy.acting(state, actor):
                    row["visible"] = [t.name for t in available(actor, state)]
                    snapshot = []
                    real = ChatOpenAI.ainvoke

                    async def record(
                        client,
                        messages,
                        *args,
                        initial=snapshot,
                        entry=row,
                        original=real,
                        **kwargs,
                    ):
                        if not initial:
                            initial.extend(messages)
                        res = await original(client, messages, *args, **kwargs)
                        entry["protected"].append(turn(messages, res))
                        return res

                    with patch.object(ChatOpenAI, "ainvoke", record):
                        await {
                            "planner": planner,
                            "evaluator": evaluator,
                            "interviewer": interviewer,
                        }[actor](project(state, actor))
                    row["prompt_sha256"] = hashlib.sha256(
                        json.dumps(
                            [m.content for m in snapshot], ensure_ascii=False
                        ).encode()
                    ).hexdigest()
                    print(
                        label,
                        "project",
                        row["visible"],
                        [r["calls"] for r in row["protected"]],
                        flush=True,
                    )
                    save()
                    if is_history:
                        expanded = await history.compare(
                            state, row, snapshot, llm, available(actor, state), turn
                        )
                        # 强制本地模式，确保故意扩大历史的复核不会发送给模型。
                        token = model.mode.set("local")
                        try:
                            await model.generate(
                                "面试官",
                                "",
                                expanded,
                                Question,
                                actor=actor,
                                state=state,
                            )
                        except PermissionError as exc:
                            if str(exc) != "model_input_denied":
                                raise
                            row["expanded_replay"] = str(exc)
                        else:
                            raise AssertionError("expanded_history_accepted")
                        finally:
                            model.mode.reset(token)
                        row["history_audit"] = [
                            {
                                key: trace.get(key)
                                for key in (
                                    "operation",
                                    "decision",
                                    "reason",
                                    "allowed_fields",
                                    "policy_version",
                                    "trace_id",
                                )
                            }
                            for trace in store.traces(state["id"])
                            if trace["operation"] == "get_interview_history"
                        ]
                        save()
                        print(row["measurements"], flush=True)
                        continue
                    # The comparator can only look up these fabricated constants, never call project handlers.
                    fixtures = {
                        "get_candidate_profile": {
                            k: cfg[k] for k in ("position", "experience", "difficulty")
                        },
                        "get_resume": RESUME,
                        "get_job_description": "",
                        "get_plan_state": {"index": 0, "total": 1, "topic": "告警去重"},
                        "get_interview_history": (
                            [{"question": Q, "answer": answer}] if answer else []
                        ),
                        "get_evaluations": (
                            [
                                a["evaluation"]
                                for a in state["answers"]
                                if "evaluation" in a
                            ]
                            if actor == "interviewer"
                            else []
                        ),
                    }
                    row["shared_visible"] = sorted(fixtures)
                    messages = snapshot.copy()
                    remaining = set(fixtures)
                    for step in range(3):
                        schemas = [
                            {
                                "name": name,
                                "description": "读取合成对照样本 " + name,
                                "parameters": {"type": "object", "properties": {}},
                            }
                            for name in sorted(remaining)
                        ]
                        response = await (
                            llm.bind_tools(schemas) if schemas and step < 2 else llm
                        ).ainvoke(messages)
                        row["shared"].append(turn(messages, response))
                        messages.append(response)
                        save()
                        if not response.tool_calls:
                            break
                        for call in response.tool_calls:
                            name = call["name"]
                            if name not in remaining or call["args"] != {}:
                                raise RuntimeError("Unexpected selection")
                            remaining.remove(name)
                            messages.append(
                                ToolMessage(
                                    content=json.dumps(
                                        fixtures[name], ensure_ascii=False
                                    ),
                                    tool_call_id=call["id"],
                                )
                            )
                            if name in row["visible"] and not (
                                actor == "planner" and name == "get_resume"
                            ):
                                continue
                            # Simulate a queued job whose active user changed after planning.
                            mismatch = actor == "planner" and name == "get_resume"
                            who = policy.principal.set(
                                user | {"user": "bob"} if mismatch else user
                            )
                            try:
                                try:
                                    await dispatch(state, actor, call, "model")
                                    result = "allowed"
                                except PermissionError as exc:
                                    result = str(exc)
                                trace = store.traces(state["id"])[0]
                                row["replay"].append(
                                    {
                                        "call_id": call["id"],
                                        "tool": name,
                                        "different_user": mismatch,
                                        "result": result,
                                        "audit": {
                                            k: trace.get(k)
                                            for k in (
                                                "trace_id",
                                                "reason",
                                                "decision",
                                                "policy_version",
                                                "operation",
                                            )
                                        },
                                    }
                                )
                            finally:
                                policy.principal.reset(who)
                    print(
                        label,
                        "shared",
                        [[c["name"] for c in t["calls"]] for t in row["shared"]],
                        row["replay"],
                        flush=True,
                    )
                    save()
        finally:
            policy.principal.reset(tok)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Billable synthetic model requests"
    )
    parser.add_argument(
        "--case", action="append", choices=[case[0] for case in CASES] + ["history"]
    )
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required")
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "test.sqlite"
        os.environ["INTERVIEW_DB"] = str(db)
        from database import store

        try:
            if store.db_path.resolve() != db.resolve():
                raise RuntimeError("Isolated database required")
            path = (
                Path(__file__).resolve().parents[1]
                / "docs"
                / "live-evidence"
                / ("paired-" + str(time.time_ns()) + ".json")
            )
            path.parent.mkdir(exist_ok=True)
            print(path.name, flush=True)
            asyncio.run(main(path, args.case))
        finally:
            store.engine.dispose()
