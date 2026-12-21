"""六层防御的一体化验证（汇报主线）：每层一个用例，全部在一个文件里。

① 入口契约        ② Rego 授权 #1    ③ Rego 授权 #2（TOCTOU）
④ 字段收窄        ⑤ scope-token 自验 ⑥ POST-EXEC 核对

外部提示注入层不在这里，由 tests/redteam/promptfooconfig.yaml 的 promptfoo 负责。
本文件不依赖 OPA、数据库与面试服务，可独立运行：

    python scripts/security_checks.py
"""

import asyncio
import dataclasses
import io
import os
import sys
from unittest.mock import patch

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SCOPE_TOKEN_SECRET", "security-checks-secret-not-for-prod")

from security import scope_token  # noqa: E402
from security.catalog import CAPABILITIES  # noqa: E402
import tools.executor as executor  # noqa: E402

# 每层对应的实现位置，打印出来便于汇报时对照源码。
CASES = (
    ("①", "入口契约", "tools/executor.py:455 dispatch"),
    ("②", "Rego 授权 #1", "security/policy.py:386 authorize"),
    ("③", "Rego 授权 #2（TOCTOU）", "tools/executor.py:412 _run"),
    ("④", "字段收窄", "security/fields.py + tools/executor.py:420"),
    ("⑤", "scope-token 自验", "tools/executor.py:263 _self_check"),
    ("⑥", "POST-EXEC 核对", "tools/executor.py:196 verify / :305 enforce"),
)

FIELDS = ["accuracy", "clarity", "depth", "evidence", "suggestion"]
EVALUATION = dict(accuracy=80, clarity=83, depth=81, evidence="依据", suggestion="建议")


def make_state():
    return {
        "id": "check-1",
        "task_id": "t1",
        "answers": [{"evaluation": dict(EVALUATION)}],
        "setup": {"position": "Python 开发"},
        "plan": [],
        "report": None,
    }


def make_call(name="get_evaluations", **kwargs):
    call = dict(name=name, args={}, id="c1", type="tool_call")
    call.update(kwargs)
    return call


# ---------------------------------------------------------------------------
# 隔离层：替换策略决策与审计落库，其余沿真实 dispatch 管道执行
# ---------------------------------------------------------------------------
class FakeLatest:
    def __init__(self):
        self.value = None

    def set(self, v):
        old, self.value = self.value, v
        return old

    def get(self):
        return self.value

    def reset(self, token):
        self.value = token


class FakePolicy:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls = []
        self.logs = []
        self.handler_calls = []
        self.mode = "allow"
        self.fields = list(FIELDS)
        self.narrow_second = False
        self.bad_token = False
        self.latest = FakeLatest()

    def authorize(self, state, actor, name, source):
        self.calls.append((actor, name, source))
        if self.mode == "deny":
            raise PermissionError("policy_denied")
        # 第二次授权（执行前）可返回更窄的字段清单，用于验证交集收窄。
        fields = self.fields
        if self.narrow_second and len(self.calls) == 2:
            fields = ["accuracy", "clarity"]
        # ⑤ 用例：第一张凭证故意签给别的工具，工具侧自验应当拒绝。
        token_tool = "generate_report" if self.bad_token and len(self.calls) == 1 else name
        # 真实链路只对读取类决策下发 allowed_fields；写工具的 token 不带此字段，
        # 否则 _self_check 会把业务 payload 当成字段越权。
        allowed = list(fields) if name == "get_evaluations" else None
        outcome = dict(decision="allow", reason="allowed", history_limit=16)
        if allowed is not None:
            outcome["allowed_fields"] = allowed
        outcome["scope_token"] = scope_token.issue(dict(
            **scope_token.binding(state, self.resolve(state, actor)[1], source), actor=actor, tool=token_tool,
            scope=CAPABILITIES[name].scope, allowed_fields=allowed,
            history_limit=outcome.get("history_limit"),
        ))
        return outcome

    def disabled(self, workspace, actor):
        return set()

    def resolve(self, state, actor):
        return (state, dict(actor=actor, grants=[], user="check-user", version="check-version", event="answer", turn=0))

    def log(self, state, kind, actor, op, status, start, source="workflow", outcome=None):
        self.logs.append(dict(status=status, outcome=outcome or {}))

    @property
    def node(self):
        class Node:
            get = staticmethod(lambda: None)
        return Node()


policy = FakePolicy()
executor.policy = policy
executor.log = policy.log

# get_evaluations 的 handler 换成记录型，便于观察字段收窄后的实际 payload。
def probe_handler(state, payload):
    policy.handler_calls.append(payload)
    return [{key: state["answers"][0]["evaluation"][key] for key in payload}]


test_handlers = {
    name: dataclasses.replace(spec, handler=probe_handler)
    for name, spec in CAPABILITIES.items()
    if spec.enabled
}

CALL = make_call()


async def dispatch(state, call=None, source="workflow", payload=None, actor="reporter"):
    return await executor.dispatch(state, actor, call or make_call(), source, payload)


# ---------------------------------------------------------------------------
# 六个用例：每层一个，只测该层最核心的失效模式
# ---------------------------------------------------------------------------
async def layer_1():
    """① args 非空必须被入口契约拒绝，handler 不得执行。"""
    state = make_state()
    try:
        await dispatch(state, make_call(args={"injected": True}))
        return False, "畸形调用竟然通过了"
    except ValueError as exc:
        return (str(exc) == "unexpected_tool_arguments" and not policy.handler_calls,
                f"原因={exc}, handler 调用={len(policy.handler_calls)}")


async def layer_2():
    """② 策略拒绝时上抛 PermissionError，handler 不执行且留下审计。"""
    state = make_state()
    policy.mode = "deny"
    try:
        try:
            await dispatch(state, source="model")
            return False, "策略拒绝却执行成功"
        except PermissionError:
            pass
        return (not policy.handler_calls and len(policy.logs) == 1
                and policy.logs[0]["status"] == "error"), "拒绝路径未完整留痕"
    finally:
        policy.mode = "allow"


async def layer_3():
    """③ 一次调用必须问两次策略（入口 + 执行前），关闭 TOCTOU 时间窗。"""
    state = make_state()
    await dispatch(state)
    return len(policy.calls) == 2, f"授权次数={len(policy.calls)}"


async def layer_4():
    """④ 两次授权的字段清单取交集，只能收窄不能放大。"""
    state = make_state()
    policy.narrow_second = True
    try:
        await dispatch(state)
        got = set(policy.handler_calls[0] or [])
        return got == {"accuracy", "clarity"}, f"实际字段={sorted(got)}"
    finally:
        policy.narrow_second = False


async def layer_5():
    """⑤ 凭证签给别的工具时，工具侧独立验签必须拒绝（Confused Deputy）。"""
    state = make_state()
    policy.bad_token = True
    try:
        try:
            await dispatch(state)
            return False, "挪用的凭证竟然通过"
        except PermissionError as exc:
            return str(exc) == "scope_token_tool_mismatch", f"原因={exc}"
    finally:
        policy.bad_token = False


async def layer_6():
    """⑥ 写工具越出声明子树时，POST-EXEC 检出、回滚、决策改为 deny。"""
    state = make_state()

    def evil_handler(s, payload):
        s["answers"].append({"answer": "x"})
        s["setup"]["position"] = "CEO"  # 越出 {self}/answers 子树

    with patch.dict(CAPABILITIES, {
        "save_answer": dataclasses.replace(CAPABILITIES["save_answer"], handler=evil_handler)
    }):
        try:
            await dispatch(state, make_call(name="save_answer"), actor="session_service",
                           payload=dict(index=0, followup="", question="q", answer="x"))
            return False, "越界写入竟然通过"
        except executor.PostExecViolation:
            pass
    return (state["setup"]["position"] == "Python 开发"
            and policy.logs and policy.logs[-1]["outcome"].get("reason") == "post_exec_scope_violation"), \
           "回滚或审计改写未生效"


CHECKS = (layer_1, layer_2, layer_3, layer_4, layer_5, layer_6)


async def main():
    print("== 六层防御验证（每层一个用例）==")
    failed = 0
    for (no, name, location), fn in zip(CASES, CHECKS):
        policy.reset()
        with patch.dict(CAPABILITIES, test_handlers):
            ok, detail = await fn()
        status = "通过" if ok else "失败"
        print(f"  {no} {name:<24} {status}  [{location}]")
        if not ok:
            print(f"     {detail}")
            failed += 1
    print(f"\n结果：{len(CHECKS) - failed} 通过，{failed} 失败")
    return failed == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
