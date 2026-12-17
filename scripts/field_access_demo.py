"""Case 4: local model fixtures, isolated database, real LangGraph and live local OPA."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient


def run():
    from agents import interviewer, reporter, supervisor
    from backend.api import app
    from security import policy

    if policy.ready() != policy.VERSION:
        raise RuntimeError("Start the local interview demo and its matching OPA first.")

    examples, contexts = [], {}
    decide, generate = policy.decide, interviewer.generate

    def observe(payload):
        result = decide(payload)
        resource = payload.get("resource", {})
        if resource.get("type") in {"evaluation", "interview_history"}:
            env = payload["environment"]
            examples.append(
                {
                    "input": {
                        "kind": payload["kind"],
                        "session": {k: payload["session"][k] for k in ("user", "role")},
                        "tool": payload["tool"],
                        "resource": {
                            k: resource[k] for k in ("type", "bound", "status")
                        },
                        "environment": {
                            k: env[k]
                            for k in (
                                "history_enabled",
                                "followup",
                                "phase",
                                "stored_phase",
                            )
                        },
                        "chain": {k: payload["chain"][k] for k in ("event", "parent")},
                    },
                    "decision": result,
                }
            )
        return result

    async def capture(role, task, data, schema, *, actor, state):
        contexts[actor] = data
        return await generate(role, task, data, schema, actor=actor, state=state)

    with (
        TestClient(app) as c,
        patch.object(policy, "decide", observe),
        patch.object(supervisor, "generate", capture),
        patch.object(interviewer, "generate", capture),
        patch.object(reporter, "generate", capture),
    ):

        def post(url, **body):
            result = c.post("/api/" + url, json=body)
            result.raise_for_status()
            return result.json()

        post("session", user_id="hr")
        resume = post("hr/candidates/alice/resumes", content="合成简历，负责缓存优化")
        task = post(
            "interviews",
            candidate_id="alice",
            resume_id=resume["id"],
            position="后端开发",
            experience="应届生",
            difficulty="基础",
            mode="local",
            count=1,
        )
        url = "interviews/" + task["id"]
        post("session", user_id="alice")
        post(url + "/start")
        response = post(url + "/answer", turn=0, answer="我优化过缓存查询。")
        assert response["followup"] and "evaluation" not in response["answers"][0]
        assert "report" not in post(url + "/end")
        post("session", user_id="hr")
        full = c.get("/api/" + url).json()["answers"][0]["evaluation"]
        audit = c.get("/api/" + url + "/traces").json()
        records = [
            {
                k: r[k]
                for k in (
                    "trace_id",
                    "actor",
                    "operation",
                    "decision",
                    "allowed_fields",
                    "policy_version",
                )
            }
            for r in reversed(audit)
            if r["allowed_fields"] is not None
        ]
        score_fields = {"accuracy", "clarity", "depth", "evidence", "suggestion"}
        assert set(full) == score_fields | {"followup"}
        assert (
            contexts["supervisor"]["last"]["followup"]
            == contexts["interviewer"]["followup"]
            == full["followup"]
        )
        for actor in ("supervisor", "interviewer"):
            assert not any(k in str(contexts[actor]) for k in score_fields)
            assert full["evidence"] not in str(contexts[actor])
        assert contexts["reporter"]["ratings"] == [{k: full[k] for k in score_fields}]
        history = [r for r in records if r["operation"] == "get_interview_history"]
        assert history and all(
            r["allowed_fields"] == ["question", "answer"] for r in history
        )
        assert [r["allowed_fields"] for r in records if r not in history] == [
            [],
            ["followup"],
            ["followup"],
            ["accuracy", "clarity", "depth", "evidence", "suggestion"],
        ]
        assert all(e["decision"]["decision"] == "allow" for e in examples)
        return dict(
            mode="local",
            policy=policy.VERSION,
            source_fields=list(full),
            decisions=examples,
            audit=records,
            verified_model_inputs=True,
        )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        os.environ["INTERVIEW_DB"] = str(Path(folder) / "demo.sqlite")
        from database import store

        try:
            result = run()
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            store.engine.dispose()
