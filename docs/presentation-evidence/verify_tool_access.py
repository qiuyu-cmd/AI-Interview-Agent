"""Reproduce the comparison against the local OPA with synthetic rows only."""

import asyncio, os, sys, tempfile, time
from pathlib import Path


async def compare():
    from security import policy
    from database import store
    from tools.executor import dispatch, invoke

    assert policy.ready(), "Start the local OPA first"
    # Optional evidence is captured only in this synthetic, standalone process.
    if "--example" in sys.argv:
        import json
        def capture(resp):
            payload=json.loads(resp.request.content)["input"]
            if payload.get("tool",{}).get("name")=="save_evaluation" and payload["tool"]["source"]=="model":
                resp.read()
                Path(__file__).with_name("decision-example.json").write_text(
                    json.dumps({"input":payload,"result":resp.json()["result"]},ensure_ascii=False,indent=2),encoding="utf-8")
        policy.client.event_hooks["response"].append(capture)
    token = policy.principal.set(
        dict(
            user="alice",
            role="candidate",
            owner="demo",
            workspace="demo",
            expires_at=int(time.time() * 1000) + 60000,
            permission="interview.take",
        )
    )
    cases = [
        ("interviewer", "get_plan_state", "model", None),
        ("interviewer", "get_resume", "model", "tool_not_available"),
        ("evaluator", "save_evaluation", "model", "model_write_forbidden"),
        ("evaluator", "save_evaluation", "workflow", None),
        ("planner", "get_resume", "model", "tool_not_available"),
        ("planner", "get_resume", "workflow", "tool_disabled"),
    ]
    print(
        f"{'Agent':14} {'Tool':18} {'Source':10} {'Rego decision':25} Audit    Score written"
    )
    try:
        for i, (actor, tool, source, expected) in enumerate(cases):
            if i == 4:
                with store.Session(store.engine) as db, db.begin():
                    db.add(
                        store.ModelAccess(
                            workspace="demo", actor="planner", tool="get_resume"
                        )
                    )
            writing = actor == "evaluator"
            state = dict(
                id=f"demo-{i}",
                owner="demo",
                workspace="demo",
                user_id="alice",
                created=0,
                task_id="t" + str(i),
                trace_id="trace",
                setup=dict(count=1, resume="sample"),
                answers=[],
                index=0,
                status="active" if writing else "published",
                deadline=int(time.time() * 1000) + 60000,
            )
            state["grants"] = policy.task_scopes(state)
            state["task_version"] = policy.fingerprint(state)
            store.save(state)
            reason = None
            with policy.execution(state, "answer" if writing else "start"):
                if writing:
                    with policy.acting(state, "session_service"):
                        await invoke(
                            state,
                            "session_service",
                            "save_answer",
                            dict(answer="demo", question="sample"),
                        )
                if actor == "interviewer":
                    with policy.acting(state, "planner"):
                        await invoke(
                            state,
                            "planner",
                            "save_interview_plan",
                            dict(topics=["demo"]),
                        )
                with policy.acting(state, actor):
                    try:
                        if source == "model":
                            r = await dispatch(
                                state,
                                actor,
                                dict(name=tool, args={}, id="tc", type="tool_call"),
                                "model",
                            )
                            assert "demo" in r
                        else:
                            await invoke(
                                state,
                                actor,
                                tool,
                                {"accuracy": 70} if writing else None,
                            )
                    except PermissionError as exc:
                        reason = str(exc)
            written = writing and "evaluation" in state["answers"][0]
            trace = store.traces(state["id"])[0]
            print(
                f"{actor:14} {tool:18} {source:10} {trace['reason']:25} {trace['status']:8} {written if writing else '-'}"
            )
            assert expected == reason and trace["reason"] == (expected or "allowed")
            assert written == (writing and source == "workflow")
        print("6/6 checks passed | real OPA | synthetic input | no model API")
    finally:
        policy.principal.reset(token)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "proof.sqlite"
        os.environ["INTERVIEW_DB"] = str(path)
        from database import store

        try:
            if store.db_path.resolve() != path.resolve():
                raise RuntimeError("Expected isolated database")
            asyncio.run(compare())
        finally:
            store.engine.dispose()
