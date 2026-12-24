"""面试工作流、权限及会话隔离的集成测试。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import functools
import json
import os
import time
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend import operations
from backend import model
from backend import phases
from agents import evaluator as evaluator_module
from agents import interviewer as interviewer_module
from database import store
from graph import workflow
from sandbox import pdf
from security import policy
from tools import executor
from tools.registry import RECORD_NOTE
from voice.adapter import InterviewAdapter

setup = dict(
    position="Python 开发",
    experience="应届生",
    difficulty="基础",
    count=1,
    mode="local",
)
base = "/api/interviews"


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
        first = c.post(url + "/answer", json=dict(turn=0, answer="简单自我介绍")).json()
        assert first["phase"]["name"] == "experience"
        data = c.post(url + "/answer", json=dict(turn=1, answer="（跳过）")).json()
        assert data["phase"]["name"] == "skills"
        assert data["index"] == 1 and not data["followup"]
        assert c.get(url).json() == data
        assert "report" not in c.post(url + "/end").json()
        switch(c, "hr")
        report = c.get(url).json()
        assert report["report"]["score"] == 0
        experience = report["phase_history"][1]
        assert experience["covered"] == 0 and experience["reason"] == "exhausted"


def test_tool_boundary():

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
            asyncio.run(executor.invoke(state, "interviewer", "save_evaluation", {}))
        assert store.traces("tool-test")[0]["status"] == "error"


@pytest.mark.parametrize("deny_finish", [False, True])
def test_model_contract(monkeypatch, deny_finish):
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
        tools = json.loads(request.content).get("tools", [])
        write = tools and tools[0]["function"]["name"] in {"record_note", "end_interview"}
        payload = "跳过" if write else json.dumps(next(results), ensure_ascii=False)
        message = dict(role="assistant", content=payload)
        if deny_finish and write and tools[0]["function"]["name"] == "end_interview":
            message["tool_calls"] = [
                dict(id="finish", type="function", function=dict(name="end_interview", arguments="{}"))
            ]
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
                        finish_reason="tool_calls" if "tool_calls" in message else "stop",
                        message=message,
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx2.AsyncClient, "send", mock_send)
    with TestClient(app) as c:
        url = create(c, mode="live")
        attempts = []
        original = policy.decide

        def reject_model_finish(data):
            tool = data.get("tool", {})
            if tool.get("name") == "end_interview":
                attempts.append(tool["source"])
                if tool["source"] == "model":
                    return dict(decision="deny", reason="tool_phase_denied", policy_version=policy.VERSION)
            return original(data)

        if deny_finish:
            monkeypatch.setattr(policy, "decide", reject_model_finish)
        r = c.post(
            url + "/answer", json={"turn": 0, "answer": "可以利用索引减少扫描行数。"}
        )
        if deny_finish:
            assert r.status_code == 403
            assert attempts == ["model"]
            assert c.get(url).json()["status"] == "active"
            return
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


def test_pdf_sandbox_failure(monkeypatch, tmp_path):
    """在原有 HR 接口验证权限、服务故障及超时响应。"""
    monkeypatch.setenv("INTERVIEW_SANDBOX_HOME", str(tmp_path))
    url = "/api/hr/extract?filename=cv.pdf"

    def timeout(raw):
        raise pdf.TaskTimeout

    with TestClient(app) as client:
        switch(client, "alice")
        assert client.post(url, content=b"%PDF-1.7").status_code == 403
        switch(client, "hr")
        assert client.post(url, content=b"%PDF-1.7").status_code == 503
        monkeypatch.setattr(pdf, "extract_pdf", timeout)
        assert client.post(url, content=b"%PDF-1.7").status_code == 504
        assert client.post(url + ".txt", content=b"demo").json() == {"content": "demo"}


@pytest.mark.skipif(
    os.getenv("INTERVIEW_PDF_LIVE") != "1", reason="需要本机 OpenSandbox 和 Docker"
)
def test_pdf_sandbox_live():
    """两份合成简历并发上传，使用真实 OPA、OpenSandbox 和解析镜像。"""
    url = "/api/hr/extract?filename=resume.pdf"
    samples = Path(__file__).parent / "sandbox"
    with TestClient(app) as client:
        switch(client, "hr")

        def upload(name):
            data = (samples / name).read_bytes()
            response = client.post(url, content=data)
            assert response.status_code == 200, response.status_code
            return response.json()["content"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(upload, ("english.pdf", "chinese.pdf"))
        # 核对页首、两段项目、技能与页尾，防止空白、截断或并发串读。
        english_fields = (
            "Maya Chen", "Python Backend Engineer", "Cedar Quay Logistics",
            "Reliable shipment events", "Warehouse search cache",
            "RabbitMQ", "Harbor Ridge University",
        )
        chinese_fields = (
            "林知遥", "数据分析师", "栖禾零售科技", "新会员首月复购实验",
            "门店库存预警看板", "Power BI", "明川大学",
        )
        for field in english_fields:
            assert field in first and field not in second
        for field in chinese_fields:
            assert field in second and field not in first
        assert len(first) > 1200 and len(second) > 600
        assert client.post(url, content=b"%PDF-invalid").status_code == 422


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
    from tools.executor import dispatch, available
    from database.store import ModelAccess, engine, Session

    with Session(engine) as db, db.begin():
        db.add(ModelAccess(workspace="isolated", actor="planner", tool="get_resume"))
    state = dict(id="access-denied", answers=[], workspace="isolated")
    assert "get_resume" not in [t.name for t in available("planner", state)]
    from security.execution import read_access
    from security.catalog import GRANTS

    assert not available("planner", {"workspace": "other"})
    assert "get_resume" not in read_access("planner", state, GRANTS)
    assert "get_resume" in read_access("planner", {"workspace": "other"}, GRANTS)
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
    export = operations.export_report

    def change_report(state):
        with store.engine.begin() as db:
            table = store.Interview
            sid = state["id"]
            current = db.scalar(store.select(table.state).where(table.id == sid))
            current["report"]["summary"] = "different version"
            db.execute(store.update(table).where(table.id == sid).values(state=current))
        return export(state)

    with TestClient(app) as c:
        url = create(c)
        assert c.post(url + "/end").is_success
        switch(c, "hr")
        monkeypatch.setattr(operations, "export_report", change_report)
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
            and row["operation"] != "get_interview_history"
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


def test_hr_cannot_reassign_workflow_tools():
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
            if name != "unknown":
                assert visible[name]["enabled"]
                assert visible[name]["model_agents"] == visible[name]["agents"]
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


def test_six_phase_interview():
    """完整面试只对三类主问题评分，反问不向候选人泄露内部评价。"""
    with TestClient(app) as client:
        url = create(client, count=5)
        initial = client.get(url).json()
        assert initial["phase"]["name"] == "opening"
        assert initial["phase"]["coverage"] is None
        assert (
            client.post(
                url + "/answer", json={"turn": 0, "answer": "介绍", "phase": "closing"}
            ).status_code
            == 422
        )
        replies = [
            ("介绍自己", "experience"),
            ("项目收益提高20%", "experience"),
            ("节省2天", "skills"),
            ("改进3项指标", "skills"),
            ("延迟降低50%", "behavioral"),
            ("组织了3次会议", "qa"),
            ("这次面试安排了几道题？", "closing"),
        ]
        for turn, (text, expected) in enumerate(replies):
            result = client.post(url + "/answer", json=dict(turn=turn, answer=text))
            assert result.is_success, result.text
            data = result.json()
            assert data["phase"]["name"] == expected
            assert "evaluation" not in result.text and "report" not in data
            if turn == 1:
                assert data["phase"]["coverage"] == 0.5
                assert client.post(url + "/start").json() == data
        assert data["status"] == "done"
        assert "5道主问题" in data["closing_message"]
        switch(client, "hr")
        report = client.get(url).json()
        assert [entry["name"] for entry in report["phase_history"]] == [
            "opening",
            "experience",
            "skills",
            "behavioral",
            "qa",
        ]
        assert all(entry["elapsed_ms"] >= 0 for entry in report["phase_history"])
        assert [entry["coverage"] for entry in report["phase_history"]] == [
            None,
            1,
            1,
            1,
            None,
        ]
        answers = report["answers"]
        assert len(answers) == 7
        assert "evaluation" not in answers[0] and "evaluation" not in answers[-1]
        assert all("evaluation" in answer for answer in answers[1:-1])
        assert download(client, url)["answers"] == answers


def test_six_phase_maximum_followups():
    """每道题均发生一次追问时仍可进入反问与收尾，追问不增加覆盖率。"""
    with TestClient(app) as client:
        url = create(client, count=3)
        for turn in range(8):
            result = client.post(url + "/answer", json=dict(turn=turn, answer="没有"))
            assert result.is_success, result.text
            data = result.json()
            if turn in (1, 3, 5):
                assert data["followup"] and data["phase"]["covered"] == 1
            if turn == 6:
                assert data["phase"]["name"] == "qa"
        assert data["status"] == "done"
        switch(client, "hr")
        report = client.get(url).json()
        assert len(report["answers"]) == 8
        assert [item["covered"] for item in report["phase_history"]] == [0, 1, 1, 1, 0]


def test_six_phase_timeout_and_early_end():
    """模拟阶段超时，只推进一个阶段，并保留人工提前结束的原因。"""
    with TestClient(app) as client:
        url = create(client, count=5)
        client.post(
            url + "/answer", json=dict(turn=0, answer="简短介绍")
        ).raise_for_status()
        sid = url.split("/")[-1]
        with store.engine.begin() as database:
            row = store.Interview
            state = database.scalar(store.select(row.state).where(row.id == sid))
            state["phase_started_at"] -= 600_000
            database.execute(
                row.__table__.update().where(row.id == sid).values(state=state)
            )
        response = client.post(url + "/answer", json=dict(turn=1, answer="需要追问"))
        assert response.is_success, response.text
        assert response.json()["phase"]["name"] == "skills"
        assert response.json()["index"] == 2
        final = client.post(url + "/end").json()
        assert final["status"] == "done" and final["phase"]["name"] == "closing"
        switch(client, "hr")
        history = client.get(url).json()["phase_history"]
        assert history[1]["reason"] == "timeout" and history[1]["coverage"] == 0.5
        assert [entry["name"] for entry in history] == [
            "opening",
            "experience",
            "skills",
        ]
        assert history[-1]["reason"] == "manual_end"


def test_voice_adapter_uses_same_phases():
    """语音转写走相同的流转逻辑，完成后房间只能获取已保存的结束语。"""
    with TestClient(app) as client:
        url = create(client, count=3)
        room = "six-phase-room"
        store.bind(url.split("/")[-1], room, int(time.time() * 1000) + 60_000)
        adapter = InterviewAdapter(room)
        for turn, text in enumerate(
            ("自我介绍", "完成1个项目", "验证2项", "协作3次", "没有")
        ):
            state = asyncio.run(adapter.answer(text, turn))
            assert state["phase"] == phases.ORDER[turn + 1]
            assert state["phase"] == client.get(url).json()["phase"]["name"]
        assert state["status"] == "done"
        assert adapter.read()["closing_message"] == phases.THANKS


def test_end_before_any_scored_answer():
    """开场自述不能替代正式考察，也不应因缺少评分而无法结束。"""
    with TestClient(app) as client:
        url = create(client, count=3)
        client.post(
            url + "/answer", json=dict(turn=0, answer="自我介绍")
        ).raise_for_status()
        result = client.post(url + "/end")
        assert result.is_success, result.text
        switch(client, "hr")
        data = client.get(url).json()
        assert data["report"]["score"] is None
        assert data["phase_history"][-1]["reason"] == "manual_end"
        assert data["phase_history"][-1]["covered"] == 0


def test_phase_rejects_replayed_answer_and_wrong_history():
    """同一条主问题回答不能再次当作追问回答，错误的前序阶段也不能被接受。"""
    state = dict(
        setup={"count": 3, "duration": 10},
        plan=["a", "b", "c"],
        answers=[],
        followup=False,
        index=0,
    )
    phases.begin(state)
    phases.mark_ready(state, 1000)
    state["answers"].append(
        dict(phase="opening", answer="介绍", followup=False, index=0)
    )
    previous = phases.prepare_transition(state, True, 2000)
    state["phase"] = phases.successor(state["phase"])
    assert phases.complete_transition(state, previous) == "interviewer"
    phases.mark_ready(state, 3000)
    state["answers"].append(
        dict(phase="experience", answer="项目", followup=False, index=0)
    )
    assert phases.prepare_transition(state, True, 4000) is None
    with pytest.raises(ValueError, match="invalid_phase_answer"):
        phases.prepare_transition(state, False, 5000)
    state["answers"].append(
        dict(phase="experience", answer="详情", followup=True, index=0)
    )
    state["phase_history"][0]["name"] = "qa"
    with pytest.raises(ValueError, match="invalid_phase_order"):
        phases.prepare_transition(state, False, 6000)


def test_stage_guard_refuses_early_transition_then_allows_same_actor(monkeypatch):
    """同一主控提前推进被 OPA 拒绝，完成本阶段后同一工具可用。"""
    original = workflow.supervisor
    attempts = []

    @functools.wraps(original)
    async def try_early(view):
        # 只在经历考察的第一个考点制造一次提前请求，同时检查拒绝原因。
        if view.get("phase") == "experience" and view["index"] == 0:
            with pytest.raises(PermissionError, match="tool_phase_denied"):
                await executor.invoke(view, "supervisor", "advance_phase")
            attempts.append(view["index"])
        return await original(view)

    monkeypatch.setattr(workflow, "supervisor", try_early)
    with TestClient(app) as client:
        url = create(client, count=5)
        for turn, text in enumerate(("介绍", "完成1项", "改进2处")):
            response = client.post(url + "/answer", json=dict(turn=turn, answer=text))
            assert response.is_success, response.text
            if turn == 1:
                assert response.json()["phase"]["name"] == "experience"
        assert attempts == [0]
        assert response.json()["phase"]["name"] == "skills"
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        transitions = {
            (entry["turn"], entry["decision"], entry["reason"])
            for entry in audit
            if entry["operation"] == "advance_phase"
        }
        # 固定数据测试不追加追问。验证台使用在线模型时，应按实际轮次查找后续放行。
        assert (2, "deny", "tool_phase_denied") in transitions
        assert (3, "allow", "allowed") in transitions


def test_workflow_write_audit_and_minimal_notes():
    """检查笔记字段和本轮依据一致，正常结束由会话服务执行且只执行一次。"""
    with TestClient(app) as client:
        url = create(client, count=3)
        for turn, text in enumerate(("介绍", "1项工作", "（跳过）", "组织2次", "没有")):
            response = client.post(url + "/answer", json=dict(turn=turn, answer=text))
            assert response.is_success, response.text
            assert "notes" not in response.json()
        switch(client, "hr")
        sid = url.split("/")[-1]
        with store.engine.connect() as database:
            row = store.Interview
            state = database.scalar(store.select(row.state).where(row.id == sid))
        assert [item["turn"] for item in state["notes"]] == [2, 3, 4]
        assert state["notes"][1]["skipped"]
        for item in state["notes"]:
            assert set(item) == {
                "turn",
                "index",
                "phase",
                "followup",
                "needs_followup",
                "skipped",
                "topic",
                "content",
            }
            assert item["topic"] == item["phase"]
            rating = state["answers"][item["turn"] - 1]["evaluation"]
            assert item["content"] == rating["evidence"]
        audit = client.get(url + "/traces").json()
        for name, actor, expected in (
            ("record_note", "evaluator", 3),
            ("advance_phase", "supervisor", 5),
            ("end_interview", "session_service", 1),
        ):
            calls = [entry for entry in audit if entry["operation"] == name]
            assert len(calls) == expected
            for entry in calls:
                assert entry["actor"] == actor
                assert entry["source"] == "workflow"
                assert entry["decision"] == "allow"
                assert entry["policy_version"] == policy.VERSION


def test_end_denial_keeps_task_active_and_retry_resumes(monkeypatch):
    """结算被拒不能提交完成状态，重试只续跑未成功的节点。"""
    original = policy.decide

    def deny_end(payload):
        if payload.get("tool", {}).get("name") == "end_interview":
            return dict(
                decision="deny",
                reason="tool_phase_denied",
                policy_version=policy.VERSION,
            )
        return original(payload)

    with TestClient(app) as client:
        url = create(client, count=3)
        monkeypatch.setattr(policy, "decide", deny_end)
        assert client.post(url + "/end").status_code == 403
        assert client.get(url).json()["status"] == "active"
        monkeypatch.setattr(policy, "decide", original)
        assert client.post(url + "/end").json()["status"] == "done"
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert sum(row["operation"] == "generate_report" for row in audit) == 1
        assert {
            row["decision"] for row in audit if row["operation"] == "end_interview"
        } == {"allow", "deny"}


def test_note_denials_and_payload_privacy(monkeypatch):
    """同轮模拟越权写入，确认拒绝可审计且正文不发往 OPA。"""
    original_invoke = evaluator_module.invoke
    original_decide = policy.decide
    requests = []
    secret_marker = "内部测试标记-不应发给策略引擎"

    def capture(payload):
        if payload.get("tool", {}).get("name") == RECORD_NOTE:
            requests.append(payload)
        return original_decide(payload)

    async def challenge(view, actor, name, payload=None):
        if name != RECORD_NOTE:
            return await original_invoke(view, actor, name, payload)
        for patch in (
            {"interview_id": "other"},
            {"turn": 1},
            {"score": 100},
            {"content": None},
            {"content": " "},
            {"content": "字" * 301},
            {"content": "abc\u202e123"},
            {"topic": "unknown"},
        ):
            with pytest.raises(PermissionError, match="invalid_note_arguments"):
                await original_invoke(view, actor, name, payload | patch)
        with pytest.raises(PermissionError, match="unbound_agent"):
            await original_invoke(view | {"id": "other"}, actor, name, payload)
        for patch in ({"topic": "skills"}, {"content": secret_marker}):
            with pytest.raises(PermissionError, match="note_resource_denied"):
                await original_invoke(view, actor, name, payload | patch)
        await original_invoke(view, actor, name, payload)
        with pytest.raises(PermissionError, match="tool_phase_denied"):
            await original_invoke(view, actor, name, payload)

    monkeypatch.setattr(policy, "decide", capture)
    monkeypatch.setattr(evaluator_module, "invoke", challenge)
    with TestClient(app) as client:
        url = create(client, count=3)
        for turn, text in enumerate(("介绍", "完成1个项目")):
            response = client.post(url + "/answer", json=dict(turn=turn, answer=text))
            assert response.is_success, response.text
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        notes = [entry for entry in audit if entry["operation"] == RECORD_NOTE]
        assert sum(entry["reason"] == "invalid_note_arguments" for entry in notes) == 8
        assert sum(entry["reason"] == "note_resource_denied" for entry in notes) == 2
        assert sum(entry["decision"] == "allow" for entry in notes) == 1
        assert all(entry["turn"] == 2 for entry in notes)
        assert len(requests) == 5  # 两次资源拒绝、两次正常授权和一次重复拒绝。
        assert secret_marker not in str(requests) and secret_marker not in str(audit)
        assert "本地演练，未验证" not in str(requests) + str(audit)
        for request in requests:
            note = request["resource"]["note"]
            assert set(note) == {"topic", "turn", "length", "matches_evidence"}
            assert note["turn"] == request["environment"]["turn"] + 1


@pytest.mark.parametrize("action", ["request", "skip", "timeout"])
def test_five_agents_at_http_boundary(monkeypatch, action):
    """截获实际序列化的请求，检查整场面试中五个角色各自的数据范围。"""
    monkeypatch.setattr(model, "KEY", "test-only")
    monkeypatch.setattr(model, "MODEL", "deepseek-flash")
    monkeypatch.setattr(model, "BASE", "https://api.deepseek.com")
    calls = []
    offers = []
    replies = iter(
        [
            ("planner", {"topics": ["项目经历", "技能考点", "行为考点"]}),
            ("interviewer", {"question": "请介绍你的项目职责。"}),
            ("evaluator", _mock_rating("HINT_ONLY_ON_FOLLOWUP")),
            ("supervisor", {"decision": "followup"}),
            ("interviewer", {"question": "请说明改进效果如何。"}),
            ("evaluator", _mock_rating("")),
            ("interviewer", {"question": "怎样定位性能瓶颈？"}),
            ("evaluator", _mock_rating("")),
            ("interviewer", {"question": "怎样协调团队分歧？"}),
            ("evaluator", _mock_rating("")),
            (
                "reporter",
                {"summary": "合成报告", "strengths": [], "improvements": ["多给例子"]},
            ),
        ]
    )

    async def mock_send(self, request, **kwargs):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        body = json.loads(request.content)
        text = json.dumps(body, ensure_ascii=False)
        assert "RESUME_RAW_ONLY" not in text
        assert "PRIVATE_NOTE_ONLY" not in text
        assert "QA_ONLY" not in text
        messages = body["messages"]
        tools = body.get("tools", [])
        if tools and tools[0]["function"]["name"] != "get_plan_state":
            assert len(tools) == 1
            tool = tools[0]["function"]
            assert not tool["parameters"].get("properties")
            assert not any(x in text for x in ("项目主答", "EVIDENCE_ONLY", "合成报告", "RUBRIC_ONLY"))
            offers.append(tool["name"])
            if action == "timeout":
                raise TimeoutError
            message = dict(role="assistant", content="跳过")
            if action == "request":
                message["tool_calls"] = [dict(
                    id="call_1", type="function",
                    function=dict(name=tool["name"], arguments="{}"),
                )]
            return httpx2.Response(
                200, request=request,
                json=dict(
                    id="action", created=100, model="deepseek-flash", object="chat.completion",
                    choices=[dict(index=0, finish_reason="tool_calls" if action == "request" else "stop",
                                  message=message)],
                ),
            )
        actor, result = next(replies)
        data = json.loads(messages[-1]["content"].split("面试数据：", 1)[1])
        calls.append((actor, data))
        if actor != "planner":
            assert "JOB_ONLY" not in text
        if actor != "evaluator":
            assert "RUBRIC_ONLY" not in text
        if actor != "reporter":
            assert "EVIDENCE_ONLY" not in text and "SUGGESTION_ONLY" not in text
        if actor != "interviewer":
            assert not body.get("tools")
        if actor in {"evaluator", "reporter"}:
            assert "OPENING_ONLY" not in text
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
                        message=dict(
                            role="assistant",
                            content=json.dumps(result, ensure_ascii=False),
                        ),
                    )
                ],
            ),
        )

    monkeypatch.setattr(httpx2.AsyncClient, "send", mock_send)
    with TestClient(app) as client:
        url = create(
            client,
            mode="live",
            count=3,
            resume="Redis RESUME_RAW_ONLY",
            jd="JOB_ONLY",
            rubric="RUBRIC_ONLY",
        )
        sid = url.split("/")[-1]
        with store.engine.begin() as database:
            row = store.Interview
            state = database.scalar(store.select(row.state).where(row.id == sid))
            state["notes"] = [{"turn": 0, "content": "PRIVATE_NOTE_ONLY"}]
            database.execute(
                row.__table__.update().where(row.id == sid).values(state=state)
            )
        for turn, answer in enumerate(
            ("OPENING_ONLY", "项目主答", "项目补充", "技能回答", "行为回答", "QA_ONLY")
        ):
            result = client.post(url + "/answer", json=dict(turn=turn, answer=answer))
            assert result.is_success, result.text
        assert result.json()["status"] == "done"
        assert len(calls) == 11
        assert calls[0][1]["简历技能"] == {"skills": ["Redis"]}
        assert calls[0][1]["岗位描述"] == "JOB_ONLY"
        assert "行为考点" not in str(calls[1][1])
        assert [
            i
            for i, (_, data) in enumerate(calls)
            if "HINT_ONLY_ON_FOLLOWUP" in str(data)
        ] == [3, 4]
        assert set(calls[3][1]["last"]) == {"question", "answer", "followup"}
        assert calls[3][1]["last"]["answer"] == "项目主答"
        for actor, data in calls:
            if actor in {"interviewer", "evaluator"}:
                assert len(data["history"]) <= (4 if actor == "interviewer" else 2)
                assert all(
                    set(row) == {"question", "answer"} for row in data["history"]
                )
        assert [row["answer"] for row in calls[9][1]["history"]] == [
            "技能回答",
            "行为回答",
        ]
        report_data = calls[-1][1]
        assert len(report_data["answers"]) == len(report_data["ratings"]) == 4
        assert all(
            set(row) == {"accuracy", "clarity", "depth", "evidence", "suggestion"}
            for row in report_data["ratings"]
        )
        switch(client, "hr")
        assert "PRIVATE_NOTE_ONLY" not in client.get(url).text
        audit = client.get(url + "/traces").json()
        for name, total in (("record_note", 4), ("advance_phase", 5), ("end_interview", 1)):
            assert offers.count(name) == total
            rows = [r for r in audit if r["operation"] == name]
            if action != "request" and name == "record_note":
                assert not rows
                continue
            assert len(rows) == total
            source = "model" if action == "request" else "workflow"
            assert all(r["source"] == source and r["decision"] == "allow" for r in rows)
        history_calls = [r for r in audit if r["operation"] == "get_interview_history"]
        assert history_calls and all(
            r["allowed_fields"] == ["question", "answer"] for r in history_calls
        )


def _mock_rating(hint):
    return dict(
        accuracy=72,
        clarity=80,
        depth=61,
        evidence="EVIDENCE_ONLY",
        suggestion="SUGGESTION_ONLY",
        followup=hint,
    )


@pytest.mark.parametrize("attack", ["extra_field", "replace_answer", "inject_hint"])
def test_model_input_fails_before_send(monkeypatch, attack):
    """即使组装提示词时夹带数据，也必须在第一次发送之前拒绝。"""
    original = interviewer_module.generate

    async def tamper(role, task, data, schema, *, actor, state):
        if attack == "extra_field":
            data["notes"] = ["PRIVATE_NOTE"]
        elif attack == "replace_answer":
            data["history"][-1]["answer"] = "OTHER_INTERVIEW"
        else:
            data["followup"] = "UNAUTHORIZED_HINT"
        return await original(role, task, data, schema, actor=actor, state=state)

    with TestClient(app) as client:
        url = create(client, count=3)
        monkeypatch.setattr(interviewer_module, "generate", tamper)
        result = client.post(url + "/answer", json=dict(turn=0, answer="自我介绍"))
        assert result.status_code == 403
        assert client.get(url).json()["phase"]["name"] == "opening"
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert (
            audit[0]["decision"] == "deny"
            and audit[0]["reason"] == "model_input_denied"
        )


def test_read_handler_cannot_smuggle_evaluation(monkeypatch):
    """读操作即使不修改状态，也不能向面试官多返回私有字段。"""
    original = operations._history

    def leaky_handler(state, limit):
        rows = original(state, limit)
        rows[-1]["evaluation"] = {"evidence": "PRIVATE_EVIDENCE"}
        return rows

    with TestClient(app) as client:
        url = create(client, count=3)
        monkeypatch.setattr(operations, "_history", leaky_handler)
        response = client.post(url + "/answer", json=dict(turn=0, answer="自我介绍"))
        assert response.status_code == 403
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert any(
            row["reason"] == "invalid_read_result" and row["decision"] == "deny"
            for row in audit
        )
        assert "PRIVATE_EVIDENCE" not in str(audit)


@pytest.mark.parametrize(
    "bad_grant",
    [
        {"allowed_fields": ["question", "answer", "evaluation"]},
        {"history_limit": 5},
        {"history_limit": True},
        {"history_limit": 0},
    ],
)
def test_history_limits_intersection_and_invalid_grant(monkeypatch, bad_grant):
    """两次决策取更小的历史范围，异常字段或过大的授权必须拒绝。"""
    original = policy.decide
    read_count = 0
    limits = []
    capture = interviewer_module.generate
    invalid = False

    def narrow(request):
        nonlocal read_count
        decision = original(request)
        tool = request.get("tool", {})
        if (
            tool.get("name") == "get_interview_history"
            and tool["actor"] == "interviewer"
        ):
            read_count += 1
            if invalid:
                decision.update(bad_grant)
            elif read_count % 2:
                decision["history_limit"] = 1
        return decision

    async def inspect(role, task, data, schema, *, actor, state):
        limits.append([row["answer"] for row in data["history"]])
        return await capture(role, task, data, schema, actor=actor, state=state)

    monkeypatch.setattr(policy, "decide", narrow)
    monkeypatch.setattr(interviewer_module, "generate", inspect)
    with TestClient(app) as client:
        url = create(client, count=5)
        for turn, text in enumerate(("开场", "完成1项")):
            result = client.post(url + "/answer", json=dict(turn=turn, answer=text))
            assert result.is_success, result.text
        assert limits == [["开场"], ["完成1项"]]
        invalid = True
        result = client.post(url + "/answer", json=dict(turn=2, answer="完成2项"))
        assert result.status_code == 403
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert any(row["reason"] == "invalid_field_grant" for row in audit)


def test_write_operation_cannot_return_private_state(monkeypatch):
    """写操作夹带本场私有数据时，拒绝结果并回滚本轮。"""
    original = operations._save_answer

    def leaky_write(state, payload):
        original(state, payload)
        return {"resume": state["setup"]["resume"]}

    with TestClient(app) as client:
        url = create(client, count=3, resume="RESUME_ONLY")
        monkeypatch.setattr(operations, "_save_answer", leaky_write)
        result = client.post(url + "/answer", json=dict(turn=0, answer="自我介绍"))
        assert result.status_code == 403
        assert client.get(url).json()["answers"] == []
        switch(client, "hr")
        audit = client.get(url + "/traces").json()
        assert audit[0]["reason"] == "unexpected_write_result"
        assert "RESUME_ONLY" not in str(audit)


def test_agent_workload_identity_binding():
    """Agent 凭证伪造、跨 actor 挪用与重放都在 PEP 被拒绝。"""
    from security import agent_identity

    state = dict(
        id="agent-identity-test",
        trace_id="trace",
        answers=[],
        user_id="alice",
        task_id="task",
        status="active",
        setup=dict(count=1),
        grants=["interview.read"],
    )
    who = policy.principal.set(
        dict(
            user="alice",
            role="candidate",
            owner="alice",
            workspace="workspace",
            expires_at=int(time.time() * 1000) + 60_000,
            permission="interview.take",
        )
    )
    try:
        with policy.execution(state, "answer"):
            with policy.acting(state, "interviewer") as ctx:
                ctx["agent_token"] = "forged.token"
                with pytest.raises(PermissionError, match="agent_identity_denied"):
                    policy.resolve(state, "interviewer")
            with policy.acting(state, "evaluator") as other:
                borrowed = other["agent_token"]
            with policy.acting(state, "reporter") as ctx:
                ctx["agent_token"] = borrowed
                with pytest.raises(PermissionError, match="agent_identity_denied"):
                    policy.resolve(state, "reporter")
            with policy.acting(state, "interviewer") as first:
                policy.resolve(state, "interviewer")
                replayed = first["agent_token"]
                original_parent = first["parent"]
                original_grants = first["grants"]
            with policy.acting(state, "interviewer") as second:
                second["agent_token"] = replayed
                second["parent"] = original_parent
                second["grants"] = original_grants
                with pytest.raises(PermissionError, match="agent_identity_replayed"):
                    policy.resolve(state, "interviewer")
        assert agent_identity.consume({"jti": "unused", "exp": 0})
    finally:
        policy.principal.reset(who)
