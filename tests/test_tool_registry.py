"""权限配置回归。所有测试均使用本机 OPA 和合成数据。"""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from backend.operations import OPERATIONS
from security.catalog import GRANTS
from security.catalog import WORKFLOW
from tools.registry import PLAN_STATE
from tools.registry import REGISTRY
from tools.registry import TOOLS


RESERVED = {
    "record_note": ("note.write", "interview_note", "internal"),
    "advance_phase": ("phase.advance", "interview_phase", "internal"),
    "end_interview": ("interview.end", "interview_session", "internal"),
}


def test_reserved_assignments():
    """检查角色白名单、未启用声明与任务授权的交集。"""
    from security.policy import task_scopes
    from tools.executor import CATALOG
    from tools.executor import available
    from tools.executor import readable_names

    assert set(REGISTRY) == set(RESERVED) | {PLAN_STATE}
    assert set(CATALOG) == {PLAN_STATE}
    assert len(OPERATIONS) == 10
    assert not OPERATIONS.keys() & REGISTRY.keys()
    for name, expected in RESERVED.items():
        spec = REGISTRY[name]
        assert (spec.scope, spec.resource_type, spec.side_effect.value) == expected
        assert not spec.enabled and spec.handler is None
        assert all(name not in names for names in GRANTS.values())

    grants = task_scopes({"setup": {}})
    assert "plan.read" in grants and "question.search" not in grants
    assert not set(grants) & {"note.write", "phase.advance", "interview.end"}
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
            "data.interview.reserved_tools]",
        ],
        cwd=root,
    )
    agents, workflow, reserved = json.loads(output)
    assert {k: set(v) for k, v in agents.items()} == TOOLS
    assert {k: set(v) for k, v in workflow.items()} == WORKFLOW
    assert set(reserved) == set(RESERVED)


@pytest.mark.parametrize("source", ["workflow", "model"])
def test_disabled_even_with_incorrect_allow(monkeypatch, source):
    """保证未启用工具即使遇到错误放行也不产生副作用。"""
    from tools import executor

    state = {"id": "test"}
    audit = []
    monkeypatch.setattr(executor.policy, "resolve", lambda *_: (state, {}))
    monkeypatch.setattr(executor.policy, "authorize", lambda *_: {"decision": "allow"})
    monkeypatch.setattr(executor, "log", lambda *args: audit.append(args[-1]))
    for name in RESERVED:
        call = {"id": "t", "args": {}, "name": name}
        with pytest.raises(PermissionError, match="tool_disabled"):
            asyncio.run(executor.dispatch(state, "interviewer", call, source))
        assert audit[-1]["decision"] == "deny"
        assert audit[-1]["reason"] == "tool_disabled"
    assert state == {"id": "test"}


def test_local_token_and_scope_binding(monkeypatch):
    """检查本地随机密钥、配置优先级与 scope 绑定。"""
    from backend import settings
    from security import scope_token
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
    from tools import executor

    state = {"id": "test"}
    monkeypatch.setattr(executor.policy, "resolve", lambda *_: (state, {}))
    monkeypatch.setattr(executor.policy, "authorize", lambda *_: {"decision": "allow"})
    monkeypatch.setattr(executor, "log", lambda *_: None)
    for actor, names in WORKFLOW.items():
        for name in names & OPERATIONS.keys():
            with pytest.raises(PermissionError, match="tool_not_available"):
                executor.make_tool(name)
            call = {"id": "t", "args": {}, "name": name}
            with pytest.raises(PermissionError, match="tool_not_available"):
                asyncio.run(executor.dispatch(state, actor, call, "model"))
    assert state == {"id": "test"}
