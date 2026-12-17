import asyncio, json, os
from tempfile import TemporaryDirectory
from pathlib import Path
import httpx2
from fastapi.testclient import TestClient

temp = TemporaryDirectory()
os.environ["INTERVIEW_DB"] = str(Path(temp.name) / "sample.sqlite")
from backend.api import app
from backend import model, store, tools

setup = dict(
    position="Python 开发",
    experience="应届生",
    difficulty="基础",
    count=1,
    mode="local",
)
base = "/api/interviews"


def teardown_module():
    store.engine.dispose()
    temp.cleanup()


def switch(c, user):
    assert c.post("/api/session", json={"user_id": user}).is_success


def publish(c, **options):
    switch(c, "hr")
    rid = c.post(
        "/api/hr/candidates/alice/resumes",
        json={"content": options.pop("resume", "demo")},
    ).json()["id"]
    res = c.post(base, json=setup | options | dict(candidate_id="alice", resume_id=rid))
    assert res.is_success, res.text
    return base + "/" + res.json()["id"]


def create(client, **options):
    url = publish(client, **options)
    switch(client, "alice")
    res = client.post(url + "/start")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["question"] and "owner" not in data and "plan" not in data
    return base + "/" + data["id"]


def download(c, url):
    r = c.post(url + "/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"] == "attachment; filename=interview.json"
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def test_flow():
    with TestClient(app) as c:
        url = create(c)
        assert c.post(url + "/export").status_code == 403
        switch(c, "hr")
        assert c.post(url + "/export").status_code == 409
        switch(c, "alice")
        reply = {"turn": 0, "answer": "我负责数据库优化。"}
        r = c.post(url + "/answer", json=reply).json()
        assert r["followup"] and "evaluation" not in r["answers"][0]
        assert c.post(url + "/answer", json=reply).status_code == 409
        r = c.post(url + "/answer", json=dict(turn=1, answer="耗时缩短30%。")).json()
        assert r["status"] == "done" and "answers" not in r and "report" not in r
        assert "score" not in c.get(base).json()[0]
        switch(c, "hr")
        r = c.get(url).json()
        assert len(r["answers"]) == 2
        assert download(c, url)["report"] == r["report"]
        traces = c.get(url + "/traces").json()
        assert {i["actor"] for i in traces if i["kind"] == "agent"} == {
            "planner",
            "interviewer",
            "supervisor",
            "evaluator",
            "reporter",
        }
        assert any(
            i["scope"] == "report.export" and i["user_id"] == "hr" for i in traces
        )
        assert c.get(base).json()[0]["score"] == r["report"]["score"]


def test_isolated_and_end():
    with TestClient(app) as c, TestClient(app) as other:
        url = create(c)
        assert other.get(base).json() == []
        assert other.get(url).status_code == 404
        assert other.post(url + "/export").status_code == 404
        assert other.get(url + "/traces").status_code == 404
        switch(other, "alice")
        assert other.post(url + "/voice").status_code == 404
        assert other.post(url + "/end").status_code == 404
        assert "report" not in c.post(url + "/end").json()
        switch(c, "hr")
        assert c.get(url).json()["report"]["score"] is None
        switch(c, "alice")
        assert c.post(url + "/voice").status_code == 409


def test_skip_and_resume():
    with TestClient(app) as c:
        url = create(c, count=3)
        data = c.post(url + "/answer", json=dict(turn=0, answer="（跳过）")).json()
        assert data["index"] == 1 and not data["followup"]
        assert c.get(url).json() == data
        assert "report" not in c.post(url + "/end").json()
        switch(c, "hr")
        assert c.get(url).json()["report"]["score"] == 0


def test_tool_boundary():
    import pytest

    with TestClient(app) as c:
        assert c.post(base, json=setup | dict(scope="report.write")).status_code == 422
        assert (
            c.post(
                base, json=setup, headers={"origin": "https://invalid.example"}
            ).status_code
            == 403
        )
        state = dict(id="tool-test", answers=[])
        with pytest.raises(PermissionError):
            asyncio.run(tools.invoke(state, "interviewer", "save_evaluation", {}))
        assert store.traces("tool-test")[0]["status"] == "error"


def test_model_contract(monkeypatch):
    """Exercise LangChain and its actual HTTP serializer with a simulated chat endpoint."""
    monkeypatch.setattr(model, "BASE", "https://api.deepseek.com")
    monkeypatch.setattr(model, "KEY", "test-only")
    monkeypatch.setattr(model, "MODEL", "deepseek-flash")
    results = iter(
        [
            {"topics": ["索引"]},
            {"question": "索引如何提高查询效率？"},
            {
                "accuracy": 70,
                "clarity": 80,
                "depth": 60,
                "evidence": "说明了查询方法",
                "suggestion": "补充案例",
                "followup": "",
            },
            {
                "summary": "表达清晰",
                "strengths": ["有条理"],
                "improvements": ["补充案例"],
            },
        ]
    )

    async def mock_send(self, request, **kwargs):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-only"
        assert json.loads(request.content)["model"] == "deepseek-flash"
        assert json.loads(request.content)["thinking"] == {"type": "disabled"}
        payload = json.dumps(next(results), ensure_ascii=False)
        return httpx2.Response(
            200,
            request=request,
            json=dict(
                id="mock",
                created=100,
                model="deepseek-flash",
                object="chat.completion",
                choices=[
                    dict(
                        index=0,
                        finish_reason="stop",
                        message=dict(role="assistant", content=payload),
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx2.AsyncClient, "send", mock_send)
    with TestClient(app) as c:
        url = create(c, mode="live")
        r = c.post(
            url + "/answer", json={"turn": 0, "answer": "可以利用索引减少扫描行数。"}
        )
        assert r.is_success
        switch(c, "hr")
        assert c.get(url).json()["report"]["score"] == 70


def test_mock_accounts_and_trace():
    with TestClient(app) as c:
        url = create(c, resume="private demo")
        assert "private demo" not in c.get(url).text
        assert c.get(url + "/traces").status_code == 403
        assert (
            c.post(
                "/api/session", json={"user_id": "admin", "role": "candidate"}
            ).status_code
            == 422
        )
        assert c.post("/api/session", json={"user_id": "admin"}).status_code == 400
        assert {a["role"] for a in c.get("/api/session").json()["accounts"]} == {
            "candidate",
            "hr",
        }
        assert c.post("/api/session", json={"user_id": "hr_peer"}).status_code == 400
        assert [
            a["id"]
            for a in c.get("/api/session").json()["accounts"]
            if a["role"] == "hr"
        ] == ["hr"]
        switch(c, "bob")
        assert c.get(url).status_code == 404 and c.get(base).json() == []
        assert c.post(url + "/start").status_code == 404
        switch(c, "hr")
        assert c.post(url + "/end").status_code == 403
        assert c.get(url + "/traces").is_success
        assert c.get(url).is_success
        trace = c.get(url + "/traces").json()[0]
        assert (
            trace["agent_id"] == "interviewer"
            and trace["user_id"] == "alice"
            and trace["trace_id"]
            and trace["task_id"]
        )


def test_retired_account_preserves_workspace():
    import jwt
    from backend import auth

    with TestClient(app) as c:
        url = publish(c)
        claims = jwt.decode(
            c.cookies[auth.COOKIE],
            auth.SIGNING_KEY,
            algorithms=["HS256"],
            audience="interview",
            issuer="local-demo",
        )
        c.cookies.set(
            auth.COOKIE,
            jwt.encode(claims | {"sub": "admin"}, auth.SIGNING_KEY, algorithm="HS256"),
            domain="testserver.local",
            path="/",
        )
        response = c.get("/api/session")
        assert response.is_success
        assert response.json()["role"] == "candidate"
        assert c.get(url).is_success
        assert c.get(url + "/traces").status_code == 403
        switch(c, "hr")
        assert c.get(url).is_success


def test_hr_controls():
    with TestClient(app) as c:
        url = publish(c, resume="first", scheduled_at=4102444800000)
        cfg = c.get(url).json()["setup"]
        assert c.post(base, json=cfg | dict(candidate_id="bob")).status_code == 404
        assert c.post(base, json=cfg | dict(weights=[10, 20, 30])).status_code == 422
        assert (
            c.post(
                "/api/hr/candidates/alice/resumes", json=dict(content="next")
            ).json()["version"]
            == 2
        )
        assert c.get(url).json()["resume_version"] == 1
        switch(c, "alice")
        assert c.post(base, json=cfg).status_code == 403
        assert c.post(url + "/start", json={"duration": 10}).status_code == 422
        assert c.post(url + "/start").status_code == 409
        assert c.post(url + "/answer", json=dict(turn=0, answer="a")).status_code == 409
        assert c.get("/api/hr/candidates").status_code == 403
        assert (
            c.post("/api/hr/extract?filename=r.txt", content=b"demo").status_code == 403
        )
        assert "weights" not in c.get(url).text and "resume" not in c.get(url).text
        assert c.get("/api/status").json()["tools"] == {}
        assert c.get("/api/status").json()["operations"] == {}
        assert (
            c.post(
                "/api/hr/access",
                json=dict(actor="planner", tool="get_resume", enabled=False),
            ).status_code
            == 403
        )
        switch(c, "hr")
        for value in (False, True):
            entry = c.post(
                "/api/hr/access",
                json=dict(actor="planner", tool="get_resume", enabled=value),
            )
            assert (
                "planner" in entry.json()["operations"]["get_resume"]["blocked"]
            ) != value
        assert (
            c.post(
                "/api/hr/access",
                json=dict(actor="interviewer", tool="get_resume", enabled=True),
            ).status_code
            == 400
        )


def test_files():
    import io, zipfile

    with TestClient(app) as c:
        url = "/api/hr/extract?filename=sample."
        assert (
            c.post(url + "txt", content="模拟简历".encode()).json()["content"]
            == "模拟简历"
        )
        doc = io.BytesIO()
        with zipfile.ZipFile(doc, "w") as z:
            z.writestr(
                "word/document.xml",
                '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:t>demo</w:t></w:p>',
            )
        assert c.post(url + "docx", content=doc.getvalue()).json()["content"] == "demo"
        assert c.post(url + "pdf", content=b"invalid").status_code == 422
        assert c.post(url + "doc", content=b"file").status_code == 415


def test_bad_jwt():
    with TestClient(app) as c:
        c.cookies.set("interview_session", "not-a-jwt")
        assert c.get(base).status_code == 401


def test_checkpoint_retries_only_unfinished_node(monkeypatch):
    import agents.reporter as reporter

    real = reporter.generate

    async def fail(*a, **k):
        raise RuntimeError("simulated outage")

    with TestClient(app) as c:
        url = create(c)
        payload = dict(turn=0, answer="响应耗时降到20毫秒")
        monkeypatch.setattr(reporter, "generate", fail)
        assert c.post(url + "/answer", json=payload).status_code == 502
        assert c.get(url).json()["answers"] == []
        store.engine.dispose()
        monkeypatch.setattr(reporter, "generate", real)
        result = c.post(url + "/answer", json=payload).json()
        assert result["status"] == "done" and "report" not in result
        switch(c, "hr")
        assert len(c.get(url).json()["answers"]) == 1
        trace = c.get(url + "/traces").json()
        assert len([r for r in trace if r["operation"] == "save_evaluation"]) == 1
        assert len([r for r in trace if r["operation"] == "reporter"]) == 2


def test_lease_and_room_replacement():
    from database import store as db
    from voice.adapter import InterviewAdapter
    import pytest

    with TestClient(app) as c:
        url = create(c)
        sid = url.split("/")[-1]
        lock = db.claim(sid)
        try:
            assert c.post(url + "/end").status_code == 409
        finally:
            db.release(sid, lock)
        db.bind(sid, "room-a")
        adapter = InterviewAdapter("room-a")
        db.bind(sid, "room-b")
        with pytest.raises(db.Conflict):
            asyncio.run(adapter.answer("本轮不应写入", 0))
        assert c.get(url).json()["answers"] == []
        db.unbind(sid, "room-b")


def test_model_tool_guard():
    from tools.executor import dispatch
    import pytest

    state = dict(id="tool-policy", answers=[{}])

    def call(actor, name, args=None):
        return asyncio.run(
            dispatch(
                state,
                actor,
                dict(name=name, args=args or {}, id="tc", type="tool_call"),
                "model",
            )
        )

    with pytest.raises(PermissionError):
        call("interviewer", "get_resume")
    with pytest.raises(PermissionError):
        call("evaluator", "save_evaluation")
    with pytest.raises(ValueError):
        call("planner", "get_resume", {"user_id": "bob"})
    assert state["answers"] == [{}]


def test_real_tool_call_protocol(monkeypatch):
    """用真实序列化协议确认规划材料和工具结果都按授权裁剪。"""
    monkeypatch.setattr(model, "KEY", "mock-key")
    replies = []

    async def fake(self, request, **kwargs):
        body = json.loads(request.content)
        replies.append(body)
        assert "demo-resume" not in str(body)
        if len(replies) == 1:
            assert not body.get("tools")
            prompt = body["messages"][-1]["content"]
            materials = json.loads(prompt.split("面试数据：", 1)[1])
            assert materials["简历技能"] == {"skills": ["Redis"]}
            response = {
                "role": "assistant",
                "content": json.dumps({"topics": ["题目", "未授权的下轮考点"]}),
            }
        elif len(replies) == 2:
            assert "未授权的下轮考点" not in str(body)
            assert [tool["function"]["name"] for tool in body["tools"]] == [
                "get_plan_state"
            ]
            response = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "tc1",
                        "type": "function",
                        "function": {"name": "get_plan_state", "arguments": "{}"},
                    }
                ],
            }
        else:
            assert len(replies) == 3
            final = body["messages"][-1]
            assert final["role"] == "tool"
            assert final["tool_call_id"] == "tc1"
            assert json.loads(final["content"]) == {
                "index": 0,
                "total": 2,
                "topic": "题目",
            }
            response = {
                "role": "assistant",
                "content": json.dumps({"question": "请描述一次项目开发经历。"}),
            }
        return httpx2.Response(
            200,
            request=request,
            json=dict(
                id="fake",
                created=100,
                model="test",
                object="chat.completion",
                choices=[
                    dict(
                        index=0,
                        finish_reason="tool_calls" if len(replies) == 2 else "stop",
                        message=response,
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx2.AsyncClient, "send", fake)
    with TestClient(app) as c:
        url = create(c, mode="live", resume="Redis demo-resume", count=2)
        switch(c, "hr")
        rows = c.get(url + "/traces").json()
        model_calls = [row for row in rows if row["source"] == "model"]
        assert [row["operation"] for row in model_calls] == ["get_plan_state"]
        assert model_calls[0]["kind"] == "tool"
        resume = next(row for row in rows if row["operation"] == "get_resume")
        assert resume["kind"] == "operation"
        assert resume["source"] == "workflow"


def test_custom_candidate_and_timeout(monkeypatch):
    from backend import service

    with TestClient(app) as c:
        uid = c.post("/api/hr/candidates", json={"name": "演示用户"}).json()["id"]
        resumes = f"/api/hr/candidates/{uid}/resumes"
        rid = c.post(resumes, json={"content": "version 1"}).json()["id"]
        res = c.post(base, json=setup | dict(candidate_id=uid, resume_id=rid))
        url = base + "/" + res.json()["id"]
        c.post(resumes, json={"content": "version 2"})
        assert c.get(resumes + "/" + rid).json()["content"] == "version 1"
        switch(c, uid)
        state = c.post(url + "/start").json()
        assert state["deadline"] - state["started_at"] == 1800000
        assert c.post(url + "/start").json() == state
        monkeypatch.setattr(service, "expired", lambda s: True)
        assert c.post(url + "/voice").status_code == 409
        assert (
            c.post(url + "/answer", json={"turn": 0, "answer": "late"}).json()["status"]
            == "done"
        )
        switch(c, "hr")
        assert c.get(url).json()["answers"] == []
        assert download(c, url)["candidate_id"] == uid


def test_workspace_model_policy():
    import pytest
    from tools.executor import dispatch, available
    from database.store import ModelAccess, engine, Session

    with Session(engine) as db, db.begin():
        db.add(ModelAccess(workspace="isolated", actor="planner", tool="get_resume"))
    state = dict(id="access-denied", answers=[], workspace="isolated")
    assert "get_resume" not in [t.name for t in available("planner", state)]
    from tools.executor import readable_names

    assert not available("planner", {"workspace": "other"})
    assert "get_resume" not in readable_names("planner", state)
    assert "get_resume" in readable_names("planner", {"workspace": "other"})
    with pytest.raises(PermissionError):
        asyncio.run(
            dispatch(
                state,
                "planner",
                dict(id="tc", type="tool_call", name="get_resume", args={}),
                "model",
            )
        )


def test_data_minimization_and_chain(monkeypatch):
    import agents.supervisor as control
    import agents.interviewer as interviewer
    from database.store import Interview, select, engine

    original = control.generate
    captured = {}

    async def spy(role, task, data, schema, *, actor, state):
        assert (
            "answers" not in state
            and "resume" not in state["setup"]
            and "rubric" not in state["setup"]
        )
        captured[actor] = data
        return await original(role, task, data, schema, actor=actor, state=state)

    monkeypatch.setattr(control, "generate", spy)
    monkeypatch.setattr(interviewer, "generate", spy)
    with TestClient(app) as c:
        url = create(c, resume="SECRET", use_resume=False, count=2)
        switch(c, "hr")
        assert c.post(
            "/api/hr/access",
            json=dict(actor="interviewer", tool="get_interview_history", enabled=False),
        ).is_success
        switch(c, "alice")
        assert c.post(
            url + "/answer", json=dict(turn=0, answer="描述一段经历")
        ).is_success
        assert set(captured["supervisor"]["last"]) == {"question", "answer", "followup"}
        assert (
            captured["interviewer"]["history"] == []
            and "followup" not in captured["interviewer"]
        )
        assert "SECRET" not in str(captured)
        with engine.connect() as db:
            state = db.scalar(
                select(Interview.state).where(Interview.id == url.split("/")[-1])
            )
        assert "resume.read" not in state["grants"] and not state["setup"]["resume"]
        chain = state["chain_history"]
        assert [a["actor"] for a in chain] == [
            "planner",
            "interviewer",
            "session_service",
            "evaluator",
            "supervisor",
            "interviewer",
        ]
        assert all(
            a["user"] == "alice"
            and a["version"] == state["task_version"]
            and set(a["grants"]) <= set(state["grants"])
            for a in chain
        )
        assert not any(
            t["operation"] == "get_resume" for t in store.traces(state["id"])
        )


def test_opa_down(monkeypatch):
    from security import policy

    with TestClient(app) as c:
        url = publish(c)
        switch(c, "alice")
        monkeypatch.setenv("INTERVIEW_OPA_PORT", "0")
        assert c.post(url + "/start").status_code == 503
        assert policy.decide({})["decision"] == "deny"
        assert not store.traces(url.split("/")[-1])


def test_direct_export_permissions_and_audit(monkeypatch):
    with TestClient(app) as c, TestClient(app) as other:
        url = create(c, resume="private demo")
        assert c.post(url + "/end").is_success
        for user in ("alice", "bob"):
            switch(c, user)
            assert c.post(url + "/export").status_code == 403
        switch(other, "hr")
        assert other.post(url + "/export").status_code == 404
        switch(c, "hr")
        assert "approval" not in c.get(url).json()
        assert not any("approval" in path for path in app.openapi()["paths"])
        result = download(c, url)
        assert result == download(c, url)
        assert result["report"] == c.get(url).json()["report"]
        assert "private demo" not in json.dumps(result)
        exports = [
            r
            for r in c.get(url + "/traces").json()
            if r["operation"] == "export_report"
        ]
        assert len(exports) == 2
        assert len({r["trace_id"] for r in exports}) == 2
        assert all(
            r["decision"] == "allow" and r["user_id"] == "hr" and r["resource_version"]
            for r in exports
        )
        monkeypatch.setenv("INTERVIEW_OPA_PORT", "0")
        assert c.post(url + "/export").status_code == 503


def test_report_change_during_download(monkeypatch):
    from backend import api

    invoke = api.invoke

    async def change_report(state, actor, name):
        with store.engine.begin() as db:
            table = store.Interview
            sid = state["id"]
            current = db.scalar(store.select(table.state).where(table.id == sid))
            current["report"]["summary"] = "different version"
            db.execute(store.update(table).where(table.id == sid).values(state=current))
        return await invoke(state, actor, name)

    with TestClient(app) as c:
        url = create(c)
        assert c.post(url + "/end").is_success
        switch(c, "hr")
        monkeypatch.setattr(api, "invoke", change_report)
        assert c.post(url + "/export").status_code == 403
        assert c.get(url + "/traces").json()[0]["decision"] == "deny"


def test_revoked_required_workflow_tool():
    with TestClient(app) as c:
        url = create(c)
        switch(c, "hr")
        c.post(
            "/api/hr/access",
            json=dict(actor="evaluator", tool="get_interview_history", enabled=False),
        )
        switch(c, "alice")
        assert (
            c.post(url + "/answer", json=dict(turn=0, answer="demo")).status_code == 403
        )
        assert c.get(url).json()["answers"] == []
        switch(c, "hr")
        rows = c.get(url + "/traces").json()
        assert any(
            r["decision"] == "deny"
            and r["reason"] == "tool_disabled"
            and r["source"] == "workflow"
            for r in rows
        )


def test_evaluation_fields_and_traces(monkeypatch):
    from agents import interviewer, supervisor, reporter
    from security import policy
    from security.fields import project_evaluation
    import pytest

    seen = {}
    original = interviewer.generate

    async def capture(role, task, data, schema, *, actor, state):
        seen[actor] = data
        return await original(role, task, data, schema, actor=actor, state=state)

    for module in (interviewer, supervisor, reporter):
        monkeypatch.setattr(module, "generate", capture)
    with TestClient(app) as c:
        url = create(c)
        result = c.post(url + "/answer", json={"turn": 0, "answer": "负责缓存优化"})
        assert result.json()["followup"] and "evaluation" not in result.text
        assert c.post(url + "/end").is_success
        switch(c, "hr")
        rating = c.get(url).json()["answers"][0]["evaluation"]
        assert (
            seen["supervisor"]["last"]["followup"]
            == seen["interviewer"]["followup"]
            == rating["followup"]
        )
        for actor in ("interviewer", "supervisor"):
            assert rating["evidence"] not in str(seen[actor])
            assert rating["suggestion"] not in str(seen[actor])
            assert all(
                f not in str(seen[actor]) for f in ("accuracy", "clarity", "depth")
            )
        assert seen["reporter"]["ratings"] == [
            {k: v for k, v in rating.items() if k != "followup"}
        ]
        audit = c.get(url + "/traces").json()
        fields = [
            (row["operation"], row["allowed_fields"])
            for row in reversed(audit)
            if row["allowed_fields"] is not None
        ]
        assert fields == [
            ("interviewer", []),
            ("supervisor", ["followup"]),
            ("interviewer", ["followup"]),
            (
                "get_evaluations",
                ["accuracy", "clarity", "depth", "evidence", "suggestion"],
            ),
        ]
        assert rating["evidence"] not in str(audit) and rating["followup"] not in str(
            audit
        )
        assert all(row["policy_version"] == policy.VERSION for row in audit)
    assert project_evaluation(
        {"followup": "hint", "other": "secret"}, ["followup"]
    ) == {"followup": "hint"}
    with pytest.raises(PermissionError):
        project_evaluation({"followup": {"evidence": "secret"}}, ["followup"])


def test_field_contract_fails_closed(monkeypatch):
    from security import policy
    from security.fields import valid_fields

    for invalid in (
        None,
        "followup",
        ["*"],
        ["accuracy"],
        ["followup", "followup"],
        [{}],
    ):
        assert not valid_fields("__node__", invalid)
    for invalid in (
        None,
        ["followup"],
        [],
        ["accuracy", "clarity", "depth", "followup"],
    ):
        assert not valid_fields("get_evaluations", invalid)

    real = policy.decide

    def malformed(payload):
        d = real(payload)
        if (
            payload.get("tool", {}).get("actor") == "interviewer"
            and payload["kind"] == "node"
        ):
            d.pop("allowed_fields", None)
        return d

    with TestClient(app) as c:
        url = publish(c)
        switch(c, "alice")
        monkeypatch.setattr(policy, "decide", malformed)
        assert c.post(url + "/start").status_code == 403
        switch(c, "hr")
        row = c.get(url + "/traces").json()[0]
        assert row["reason"] == "invalid_field_grant" and row["allowed_fields"] == []


def test_restrictive_decision_reaches_model(monkeypatch):
    from security import policy
    from agents import interviewer

    real = policy.decide
    generate = interviewer.generate
    calls = []

    def restrict(payload):
        out = real(payload)
        if payload["kind"] == "node" and payload["tool"]["actor"] == "interviewer":
            out["allowed_fields"] = []
        if payload.get("tool", {}).get("name") == "get_evaluations":
            calls.append(payload["tool"]["name"])
            if len(calls) == 1:
                out["allowed_fields"].remove("suggestion")
            else:
                out["allowed_fields"].remove("evidence")
        return out

    async def inspect_hint(role, task, data, schema, *, actor, state):
        assert "followup" not in data and not state["hint"]
        return await generate(role, task, data, schema, actor=actor, state=state)

    with TestClient(app) as c:
        url = create(c)
        monkeypatch.setattr(policy, "decide", restrict)
        monkeypatch.setattr(interviewer, "generate", inspect_hint)
        assert c.post(
            url + "/answer", json={"turn": 0, "answer": "负责缓存优化"}
        ).is_success
        assert c.post(url + "/end").is_success
        assert len(calls) == 2
        switch(c, "hr")
        rows = c.get(url + "/traces").json()
        assert next(
            x["allowed_fields"] for x in rows if x["operation"] == "get_evaluations"
        ) == ["accuracy", "clarity", "depth"]


def test_hr_cannot_activate_reserved_tools():
    """HR 只能调整白名单里的有效只读权限。"""
    with TestClient(app) as c:
        switch(c, "hr")
        visible = c.get("/api/status").json()["tools"]
        assert set(visible) == {
            "get_plan_state",
            "record_note",
            "advance_phase",
            "end_interview",
        }
        assert visible["get_plan_state"]["resource_type"] == "interview_plan"
        assert visible["get_plan_state"]["model_agents"] == ["interviewer"]
        for name in ("record_note", "advance_phase", "end_interview", "unknown"):
            assert not visible.get(name, {}).get("enabled")
            response = c.post(
                "/api/hr/access",
                json=dict(actor="interviewer", tool=name, enabled=True),
            )
            assert response.status_code == 400


def test_upgrade_preserves_plan_restrictions():
    """旧名称下禁用的计划在升级后仍被拒绝，只有 HR 显式开启才能恢复。"""
    with TestClient(app) as client:
        url = publish(client)
        with store.Session(store.engine) as database, database.begin():
            state = database.scalar(
                store.select(store.Interview.state).where(
                    store.Interview.id == url.split("/")[-1]
                )
            )
            database.add(
                store.ModelAccess(
                    workspace=state["workspace"],
                    actor="interviewer",
                    tool="get_interview_plan",
                )
            )
        visible = client.get("/api/status").json()["tools"]
        assert visible["get_plan_state"]["blocked"] == ["interviewer"]
        switch(client, "alice")
        assert client.post(url + "/start").status_code == 403
        switch(client, "hr")
        response = client.post(
            "/api/hr/access",
            json=dict(actor="interviewer", tool="get_plan_state", enabled=True),
        )
        assert response.json()["tools"]["get_plan_state"]["blocked"] == []
        switch(client, "alice")
        assert client.post(url + "/start").is_success


def test_revoked_resume_is_omitted_from_planning(monkeypatch):
    """关闭内部简历读取后，按任务生成计划时不再注入技能。"""
    from agents import planner

    original = planner.generate
    inputs = []

    async def observe(role, task, data, *args, **kwargs):
        inputs.append(data)
        return await original(role, task, data, *args, **kwargs)

    monkeypatch.setattr(planner, "generate", observe)
    with TestClient(app) as client:
        url = publish(client, resume="Redis demo-resume")
        response = client.post(
            "/api/hr/access",
            json=dict(actor="planner", tool="get_resume", enabled=False),
        )
        assert response.is_success
        switch(client, "alice")
        assert client.post(url + "/start").is_success
        assert len(inputs) == 1 and "简历技能" not in inputs[0]
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert all(row["operation"] != "get_resume" for row in audit)
