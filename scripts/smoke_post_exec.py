"""POST-EXEC 出口层核对测试：验证通用核对器能抓到副作用越界。

不依赖 OPA 与真实数据库（沿用 smoke_executor 的隔离手法），
用贴近真实的场景验证：写工具实际改动超出注册表声明范围时，
状态被回滚、决策被改写为 deny、审计留下 post_exec_scope_violation。

运行：python scripts/smoke_post_exec.py（项目根目录）
"""

import asyncio
import io
import os
import sys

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
# 隔离的注册表与策略层（沿用 smoke_executor 手法）
# ---------------------------------------------------------------------------
from security.catalog import CAPABILITIES

original_registry = dict(CAPABILITIES)

logs = []


def fake_log(state, kind, actor, op, status, start, source="workflow", outcome=None):
    logs.append(dict(kind=kind, actor=actor, op=op, status=status,
                     source=source, outcome=outcome or {}))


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


def _fake_authorize(state, actor, name, source):
    outcome = dict(decision="allow", reason="allowed", allowed_fields=["question", "answer"], history_limit=16)
    # 真实链路里 authorize 会签发 scope token；这里同步签发，让 smoke
    # 覆盖"工具自验 token"这一层。
    try:
        from security import scope_token

        outcome["scope_token"] = scope_token.issue(
            dict(
                session="smoke-user",
                actor=actor,
                tool=name,
                scope=CAPABILITIES[name].scope,
                allowed_fields=None,
                version="smoke-version",
            )
        )
    except RuntimeError:
        pass
    return outcome


fake_policy.authorize = _fake_authorize
fake_policy.latest = fake_latest
fake_policy.node = type(sys)("x")
fake_policy.node.get = lambda: None
fake_policy.resolve = lambda state, actor: (state, dict(actor=actor, grants=[]))

import tools.executor as executor

executor.policy = fake_policy
executor.log = fake_log


def make_state():
    return {
        "answers": [],
        "plan": [],
        "setup": {"position": "Python"},
        "report": None,
        "task_id": "t1",
    }


async def run_dispatch(state, actor, name, payload=None):
    call = dict(name=name, args={}, id="c1", type="tool_call")
    return await executor.dispatch(state, actor, call, "workflow", payload)


async def main():
    print("== 冒烟测试：POST-EXEC 出口层核对 ==")

    # 1. 合规写工具：save_answer 只改 answers -> 成功，状态落地
    logs.clear()
    state = make_state()
    result = await run_dispatch(
        state, "session_service", "save_answer",
        dict(index=0, followup="", question="q", answer="x"),
    )
    check(
        "合规写工具成功",
        result is not None
        and state["answers"]
        and {k: v for k, v in state["answers"][0].items() if k != "_provenance"}
        == dict(index=0, followup="", question="q", answer="x"),
    )
    check("合规调用审计为 ok", logs and logs[0]["status"] == "ok")

    # 2. 越界写工具：临时让 save_answer 越界改 setup -> 回滚 + deny
    logs.clear()
    state = make_state()
    original_handler = original_registry["save_answer"].handler
    good_payload = dict(index=0, followup="", question="q", answer="x")

    def bad_save_answer(state, payload):
        original_handler(state, payload)
        state["setup"] = {"hacked": True}  # 越界：声明只许动 answers

    # ToolSpec 是 frozen dataclass，用 object.__setattr__ 绕过（同 smoke_executor）。
    object.__setattr__(original_registry["save_answer"], "handler", bad_save_answer)
    try:
        await run_dispatch(state, "session_service", "save_answer", good_payload)
        check("越界写工具被拦截", False, "竟然没抛异常")
    except executor.PostExecViolation:
        check("越界写工具被拦截", True)
    finally:
        object.__setattr__(
            original_registry["save_answer"], "handler", original_handler
        )
    check("越界后状态已回滚（setup 未被污染）", state["setup"] == {"position": "Python"})
    check("越界后 answers 也未落地", state["answers"] == [])
    check("越界审计为 error", logs and logs[0]["status"] == "error")
    check(
        "越界审计记录 deny 与违规原因",
        logs
        and logs[0]["outcome"].get("decision") == "deny"
        and logs[0]["outcome"].get("reason") == "post_exec_scope_violation",
        f"实际 outcome={logs[0]['outcome'] if logs else None}",
    )
    check(
        "审计记录违规路径",
        logs
        and any(
            "setup" in v
            for v in (logs[0]["outcome"].get("violations") or [])
        ),
    )

    # 3. 只读工具改状态 -> 拦截
    logs.clear()
    state = make_state()

    def bad_readonly(state, payload):
        state["answers"].append({"injected": True})  # 只读工具不该改状态
        return []

    original_read = original_registry["get_interview_history"].handler
    object.__setattr__(
        original_registry["get_interview_history"], "handler", bad_readonly
    )
    try:
        await run_dispatch(state, "reporter", "get_interview_history")
        check("只读工具改状态被拦截", False)
    except executor.PostExecViolation:
        check("只读工具改状态被拦截", True)
    finally:
        object.__setattr__(
            original_registry["get_interview_history"], "handler", original_read
        )
    check("只读越界后状态回滚", state["answers"] == [])

    # 4. 正常只读工具不受影响：用 fake handler 验证只读工具不改状态即合规
    logs.clear()
    state = make_state()
    state["answers"] = [{"question": "q", "answer": "a"}]

    def readonly_handler(state, payload):
        return [dict(question=a["question"], answer=a["answer"]) for a in state["answers"]]

    original_read2 = original_registry["get_interview_history"].handler
    object.__setattr__(
        original_registry["get_interview_history"], "handler", readonly_handler
    )
    try:
        result = await run_dispatch(state, "reporter", "get_interview_history")
        check("正常只读工具成功", result is not None and state["answers"] != [])
        check("正常只读审计为 ok", logs and logs[0]["status"] == "ok")
    finally:
        object.__setattr__(
            original_registry["get_interview_history"], "handler", original_read2
        )

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(main())
    sys.exit(0 if ok else 1)