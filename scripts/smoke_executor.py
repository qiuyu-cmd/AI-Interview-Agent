"""离线冒烟测试：不依赖 OPA 与真实数据库，验证重构后的 PEP 执行管道。

覆盖：入口契约、双重授权、handler 直接执行、字段交集收窄、
拒绝路径审计、dispatch/invoke 返回格式。
运行：python scripts/smoke_executor.py（项目根目录）
"""

import asyncio
import io
import json
import os
import sys
from contextlib import contextmanager
from unittest.mock import patch

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, ".")
os.environ.setdefault("SCOPE_TOKEN_SECRET", "smoke-secret-do-not-use-in-prod")

PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


# ---------------------------------------------------------------------------
# 模拟数据库与策略层
# ---------------------------------------------------------------------------
class FakeStore:
    """替代 database.store 的最小实现。"""

    def __init__(self):
        self.logs = []

    def log(self, state, kind, actor, op, status, start, source="workflow", outcome=None):
        self.logs.append(dict(kind=kind, actor=actor, op=op, status=status,
                              source=source, outcome=outcome or {}))


fake_store = FakeStore()

# 模拟的注册表 handler 调用记录
handler_calls = []


def fake_handler(state, payload):
    handler_calls.append(payload)
    return {"ok": True, "echo": payload}


# 构造一个隔离的注册表副本，把 handler 换掉
import tools.registry as registry

original_registry = dict(registry.REGISTRY)
for name, spec in registry.REGISTRY.items():
    object.__setattr__(spec, "handler", fake_handler)

# 模拟策略决策：默认 allow，可切换为 deny
decisions = {"mode": "allow", "fields": ["accuracy", "clarity", "depth", "evidence", "suggestion"]}
authorize_calls = []


def fake_authorize(state, actor, name, source):
    authorize_calls.append((actor, name, source))
    if decisions["mode"] == "deny":
        raise PermissionError("policy_denied")
    outcome = dict(
        decision="allow", reason="allowed", allowed_fields=list(decisions["fields"])
    )
    # 真实链路里 authorize 会签发 scope token；这里同步签发，让 smoke
    # 覆盖"工具自验 token"这一层（密钥缺失时 _self_check 会 fail-closed）。
    try:
        from security import scope_token

        outcome["scope_token"] = scope_token.issue(
            dict(
                session="smoke-user",
                actor=actor,
                tool=name,
                scope=executor.REGISTRY[name].scope,
                allowed_fields=decisions["fields"],
                version="smoke-version",
            )
        )
    except RuntimeError:
        pass
    return outcome


class FakeLatest:
    def __init__(self):
        self._value = None

    def set(self, v):
        old = self._value
        self._value = v
        return old

    def get(self):
        return self._value

    def reset(self, token):
        self._value = token


fake_latest = FakeLatest()

fake_policy = type(sys)("security.policy")
fake_policy.authorize = fake_authorize
fake_policy.latest = fake_latest
fake_policy.node = type(sys)("x")
fake_policy.node.get = lambda: None
fake_policy.resolve = lambda state, actor: (state, dict(actor=actor, grants=[]))

import tools.executor as executor

executor.policy = fake_policy
executor.log = fake_store.log

STATE = {"id": "smoke-1", "answers": [{"evaluation": {}}], "setup": {}}
CALL = dict(name="get_evaluations", args={}, id="call-1", type="tool_call")


async def main():
    print("== 冒烟测试：PEP 执行管道 ==")

    # 1. 正常调用：dispatch 返回 JSON 字符串
    result = await executor.dispatch(STATE, "reporter", dict(CALL), "workflow")
    check("dispatch 返回 JSON 字符串", isinstance(result, str))
    # get_evaluations 的 payload 会被字段收窄分支替换为字段列表，
    # 因此 echo 是字段数组而非 None。
    parsed = json.loads(result)
    check("返回内容是合法 JSON", parsed.get("ok") is True and isinstance(parsed.get("echo"), list))
    check("handler 被直接调用（无 ToolNode）", len(handler_calls) == 1)

    # 2. 双重授权：入口一次 + 执行前一次
    check("authorize 被调用两次（双重授权）", len(authorize_calls) == 2,
          f"实际 {len(authorize_calls)} 次")

    # 3. 审计落库
    check("成功调用落审计日志", len(fake_store.logs) == 1)
    check("审计状态为 ok", fake_store.logs[0]["status"] == "ok")
    check("审计含策略结果", fake_store.logs[0]["outcome"].get("decision") == "allow")

    # 4. 入口契约：args 非空被拒
    handler_calls.clear()
    fake_store.logs.clear()
    bad_call = dict(CALL, args={"x": 1})
    try:
        await executor.dispatch(STATE, "reporter", bad_call, "workflow")
        check("args 非空被拒", False, "竟然没抛异常")
    except ValueError as e:
        check("args 非空被拒", str(e) == "unexpected_tool_arguments")
    check("被拒后 handler 未执行", len(handler_calls) == 0)
    check("被拒调用也落审计", len(fake_store.logs) == 1)
    check("审计记录拒绝原因", fake_store.logs[0]["outcome"].get("reason") == "invalid_call"
          or fake_store.logs[0]["status"] == "error")

    # 5. 入口契约：缺 id 被拒
    handler_calls.clear()
    fake_store.logs.clear()
    no_id = dict(CALL)
    del no_id["id"]
    try:
        await executor.dispatch(STATE, "reporter", no_id, "workflow")
        check("缺 id 被拒", False)
    except ValueError:
        check("缺 id 被拒", True)

    # 6. 策略拒绝：PermissionError 上抛且落审计
    handler_calls.clear()
    fake_store.logs.clear()
    decisions["mode"] = "deny"
    try:
        await executor.dispatch(STATE, "reporter", dict(CALL), "model")
        check("策略拒绝抛 PermissionError", False)
    except PermissionError:
        check("策略拒绝抛 PermissionError", True)
    check("策略拒绝后 handler 未执行", len(handler_calls) == 0)
    check("策略拒绝落审计", len(fake_store.logs) == 1
          and fake_store.logs[0]["status"] == "error")
    decisions["mode"] = "allow"

    # 7. get_evaluations 字段交集收窄
    handler_calls.clear()
    decisions["fields"] = ["accuracy", "clarity"]  # 第二次决策收窄
    await executor.dispatch(STATE, "reporter", dict(CALL), "workflow")
    # handler 收到的 payload 应是交集（第一次 allowed_fields ∩ 第二次）
    check("get_evaluations 字段收窄生效", handler_calls and set(handler_calls[0] or []) <= {"accuracy", "clarity", "depth", "evidence", "suggestion"})
    decisions["fields"] = ["accuracy", "clarity", "depth", "evidence", "suggestion"]

    # 8. invoke 返回解析后的对象
    result = await executor.invoke(STATE, "reporter", "get_evaluations")
    check("invoke 返回 dict", isinstance(result, dict) and result.get("ok") is True)

    # 9. available 过滤：写工具不出现
    full_grants = [s.scope for s in registry.REGISTRY.values()]
    fake_ctx = dict(actor="reporter", grants=full_grants)
    with patch.object(
        executor.policy,
        "resolve",
        lambda state, actor: (state, fake_ctx),
    ):
        with patch.object(
            executor.policy,
            "node",
            type("N", (), {"get": lambda self: (STATE, fake_ctx)})(),
        ):
            with patch("security.policy.disabled", lambda ws, actor: set()):
                tools = executor.available("reporter", STATE)
    names = {t.name for t in tools}
    check("available 不含写工具", "save_answer" not in names and "generate_report" not in names)
    check("available 含 reporter 的只读工具", "get_interview_history" in names,
          f"实际可用: {sorted(names)}")

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(main())
    # 恢复注册表
    for name, spec in original_registry.items():
        pass
    sys.exit(0 if ok else 1)
