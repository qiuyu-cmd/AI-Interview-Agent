"""权限配置回归。所有测试均使用本机 OPA 和合成数据。"""

import asyncio
import copy
import dataclasses
import json
import subprocess
from pathlib import Path

import pytest

from backend.operations import OPERATIONS
from backend.schemas import NoteInput
from security import policy
from security import scope_token
from security.catalog import GRANTS
from security.catalog import WORKFLOW
from tools import executor
from tools.registry import PLAN_STATE
from tools.registry import RECORD_NOTE
from tools.registry import REGISTRY
from tools.registry import TOOLS


CONTROLLED = {
    "record_note": ("note.write", "interview_note", "internal"),
    "advance_phase": ("phase.advance", "interview_phase", "internal"),
    "end_interview": ("interview.end", "interview_session", "internal"),
}


def test_workflow_assignments():
    """检查角色白名单、工作流写权限与任务授权的交集。"""
    from security.policy import task_scopes
    from tools.executor import CATALOG
    from tools.executor import available
    from tools.executor import readable_names

    assert set(REGISTRY) == set(CONTROLLED) | {PLAN_STATE}
    assert set(CATALOG) == {PLAN_STATE}
    assert len(OPERATIONS) == 10
    assert not OPERATIONS.keys() & REGISTRY.keys()
    for name, expected in CONTROLLED.items():
        spec = REGISTRY[name]
        assert (spec.scope, spec.resource_type, spec.side_effect.value) == expected
        assert spec.enabled and callable(spec.handler)
        assert spec.contract == (("topic", "content") if name == "record_note" else ())
        assert all(name not in names for names in TOOLS.values())
        assert sum(name in names for names in WORKFLOW.values()) == 1

    grants = task_scopes({"setup": {"count": 5}})
    assert "plan.read" in grants and "question.search" not in grants
    assert {"note.write", "phase.advance", "interview.end"} <= set(grants)
    assert "phase.advance" not in task_scopes({"setup": {"count": 2}})
    for actor in ("guardrail_observer", "vision_observer"):
        assert not GRANTS[actor]
    for actor in GRANTS:
        expected = [PLAN_STATE] if actor == "interviewer" else []
        assert [tool.name for tool in available(actor, {})] == expected
    for actor in ("interviewer", "supervisor"):
        assert readable_names(actor, {}) == {PLAN_STATE, "get_interview_history"}
    with pytest.raises(PermissionError, match="dispatch_required"):
        CATALOG[PLAN_STATE].invoke({})


def test_python_and_opa_permissions_agree():
    """实际求值并比较 Python 与 Rego 两份角色权限清单。"""
    root = Path(__file__).resolve().parents[1]
    output = subprocess.check_output(
        [
            str(root / ".runtime/opa.exe"),
            "eval",
            "-d",
            "security/opa",
            "-f",
            "raw",
            "[data.interview.model_tools, data.interview.workflow, "
            "data.interview.tool_contracts]",
        ],
        cwd=root,
    )
    agents, workflow, contracts = json.loads(output)
    assert {k: set(v) for k, v in agents.items()} == TOOLS
    assert {k: set(v) for k, v in workflow.items()} == WORKFLOW
    assert contracts == {
        name: [spec.scope, spec.resource_type, spec.side_effect.value]
        for name, spec in REGISTRY.items()
    }


@pytest.mark.parametrize("source", ["workflow", "model"])
def test_interviewer_write_denied_even_with_incorrect_allow(monkeypatch, source):
    """保证面试官即使遇到错误放行也不能写入。"""

    state = {"id": "test"}
    audit = []
    monkeypatch.setattr(executor.policy, "resolve", lambda *_: (state, {}))
    monkeypatch.setattr(executor.policy, "authorize", lambda *_: {"decision": "allow"})
    monkeypatch.setattr(executor, "log", lambda *args: audit.append(args[-1]))
    for name in CONTROLLED:
        call = {"id": "t", "args": {}, "name": name}
        with pytest.raises(PermissionError, match="tool_not_available"):
            asyncio.run(executor.dispatch(state, "interviewer", call, source))
        assert audit[-1]["decision"] == "deny"
        assert audit[-1]["reason"] == "tool_not_available"
    assert state == {"id": "test"}


def test_cannot_supply_target_or_note_payload(monkeypatch):
    """工作流和模型都不能将自填的业务参数交给正式工具。"""

    monkeypatch.setattr(executor, "log", lambda *_: None)
    state = {"id": "test", "phase": "experience"}
    for name in CONTROLLED:
        call = {"name": name, "id": "demo", "args": {}}
        with pytest.raises(PermissionError, match="unexpected_tool_payload"):
            asyncio.run(
                executor.dispatch(
                    state, "supervisor", call, "workflow", {"target": "closing"}
                )
            )
        with pytest.raises(ValueError, match="unexpected_tool_arguments"):
            asyncio.run(
                executor.dispatch(
                    state,
                    "interviewer",
                    call | {"args": {"source": "workflow"}},
                    "model",
                )
            )
    assert state == {"id": "test", "phase": "experience"}


def test_local_token_and_scope_binding(monkeypatch):
    """检查本地随机密钥、配置优先级与 scope 绑定。"""
    from backend import settings
    from tools.executor import _self_check

    monkeypatch.delenv("SCOPE_TOKEN_SECRET", raising=False)
    monkeypatch.delitem(settings.config, "SCOPE_TOKEN_SECRET", raising=False)
    claim = dict(session="alice", actor="planner", tool="get_resume", version="v1")
    good = scope_token.issue(dict(claim, scope="resume.read"))
    wrong = scope_token.issue(dict(claim, scope="plan.read"))
    _self_check({"scope_token": good}, "get_resume", "planner", None)
    with pytest.raises(PermissionError, match="scope_token_scope_mismatch"):
        _self_check({"scope_token": wrong}, "get_resume", "planner", None)
    monkeypatch.setitem(settings.config, "SCOPE_TOKEN_SECRET", "test-only-dotenv")
    assert scope_token.verify(good) is None
    configured = scope_token.issue(dict(claim, scope="resume.read"))
    monkeypatch.setenv("SCOPE_TOKEN_SECRET", "test-only-env")
    assert scope_token.verify(configured) is None


def test_model_cannot_bind_or_dispatch_business_operations(monkeypatch):
    """即使 PDP 误放行，模型也拿不到后端读取或写入能力。"""

    state = {"id": "test"}
    monkeypatch.setattr(executor.policy, "resolve", lambda *_: (state, {}))
    monkeypatch.setattr(executor.policy, "authorize", lambda *_: {"decision": "allow"})
    monkeypatch.setattr(executor, "log", lambda *_: None)
    for actor, names in WORKFLOW.items():
        for name in names - {PLAN_STATE}:
            with pytest.raises(PermissionError, match="tool_not_available"):
                executor.make_tool(name)
            call = {"id": "t", "args": {}, "name": name}
            with pytest.raises(PermissionError, match="tool_not_available"):
                asyncio.run(executor.dispatch(state, actor, call, "model"))
    assert state == {"id": "test"}


def _note_fixture():
    """使用已有一条历史笔记的合成会话模拟第二轮。"""
    payload = dict(topic="skills", content="描述了索引优化的效果。")
    state = dict(
        id="demo",
        task_id="task",
        phase="skills",
        notes=[{"turn": 1, "content": "旧笔记"}],
        answers=[
            {},
            dict(
                index=1,
                followup=False,
                answer="优化索引",
                evaluation={"evidence": payload["content"]},
            ),
        ],
    )
    token = scope_token.issue(
        dict(
            actor="evaluator",
            tool=RECORD_NOTE,
            scope="note.write",
            note_binding=policy.note_binding(state, payload),
        )
    )
    return state, payload, dict(scope_token=token, decision="allow")


def test_note_token_binding():
    """其他场次、任务、轮次或参数均不能复用同一凭证。"""
    state, payload, outcome = _note_fixture()
    executor._self_check(outcome, RECORD_NOTE, "evaluator", payload, state)
    for patch in ({"id": "other"}, {"task_id": "new"}, {"answers": [{}]}):
        with pytest.raises(PermissionError, match="scope_token_note_mismatch"):
            executor._self_check(
                outcome, RECORD_NOTE, "evaluator", payload, state | patch
            )
    with pytest.raises(PermissionError, match="scope_token_note_mismatch"):
        executor._self_check(
            outcome, RECORD_NOTE, "evaluator", payload | {"content": "替换正文"}, state
        )


@pytest.mark.parametrize("mode", ["overwrite", "extra", "change", "score", "exception"])
def test_note_write_rollback(monkeypatch, mode):
    """历史覆盖、超量追加、正文篡改、跨字段写及异常均恢复到调用前。"""
    state, payload, outcome = _note_fixture()
    before = copy.deepcopy(state)
    spec = REGISTRY[RECORD_NOTE]

    def faulty_handler(active, data):
        spec.handler(active, data)
        notes = active["notes"]
        if mode == "overwrite":
            notes[0]["content"] = "错误覆盖"
        elif mode == "extra":
            notes.append({"turn": 3})
        elif mode == "change":
            notes[-1]["content"] = "替换正文"
        elif mode == "score":
            active["answers"][-1]["evaluation"]["accuracy"] = 100
        else:
            raise RuntimeError("模拟写入中断")

    monkeypatch.setitem(
        executor.CAPABILITIES,
        RECORD_NOTE,
        dataclasses.replace(spec, handler=faulty_handler),
    )
    monkeypatch.setattr(policy, "authorize", lambda *_: outcome)
    expected = RuntimeError if mode == "exception" else executor.PostExecViolation
    with pytest.raises(expected):
        asyncio.run(
            executor._run(state, "evaluator", RECORD_NOTE, "workflow", payload, outcome)
        )
    assert state == before
    assert outcome["decision"] == "deny"


def test_note_content_boundary():
    """正文的字符数上限按 Unicode 字符计算，中文与英文一致。"""
    for length in (1, 300):
        text = "测" * length
        assert NoteInput(topic="skills", content=text).content == text
