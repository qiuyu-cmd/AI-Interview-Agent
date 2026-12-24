"""通用授权组件与旧入口的兼容性检查。"""

import httpx
import pytest

from security import pdp


@pytest.mark.parametrize(
    "reply",
    [
        {"decision": "allow", "reason": "allowed", "policy_version": "old"},
        {"decision": "allow", "reason": "denied", "policy_version": "v1"},
        {"decision": "allow"},
    ],
)
def test_opa_rejects_invalid_response(monkeypatch, reply):
    """独立客户端应校验路径与响应，拒绝不可信的允许决策。"""
    def respond(request):
        assert request.url.path == "/v1/data/example/decision"
        return httpx.Response(200, json={"result": reply})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(pdp, "client", client)
        result = pdp.decide({}, path="example/decision", version="v1")
    assert result["decision"] == "deny"
    assert result["reason"] == "pdp_unavailable"


def test_legacy_imports():
    """旧模块必须指向相同实现，避免维护两份执行入口。"""
    from backend import store as legacy_store
    from backend import tools as legacy_tools
    from backend import workflow as legacy_workflow
    from database import store
    from graph import checkpoint
    from graph import workflow
    from tools import executor

    assert legacy_tools.invoke is executor.invoke
    assert legacy_store.log is store.log
    assert legacy_workflow.build is workflow.build
    assert legacy_workflow.run is checkpoint.run
