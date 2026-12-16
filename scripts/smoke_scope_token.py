"""Scope token 冒烟测试：签发、验签、篡改、过期、挪用、字段越权。

不依赖 OPA：直接测 scope_token 模块 + executor._self_check 的判定逻辑。
运行：python scripts/smoke_scope_token.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["SCOPE_TOKEN_SECRET"] = "test-secret-do-not-use-in-prod"

from security import scope_token  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def main():
    print("== 冒烟测试：Scope Token ==")

    claim = dict(
        session="alice",
        actor="interviewer",
        tool="save_answer",
        scope="{self}/answers",
        allowed_fields=["index", "followup", "question", "answer"],
        version="abc123",
    )

    # 1. 签发 + 验签往返
    token = scope_token.issue(claim)
    got = scope_token.verify(token)
    check("签发后验签通过", got is not None)
    check("claim 内容一致", got and got["tool"] == "save_answer")
    check("自动盖 issued_at/expires_at", got and "issued_at" in got and "expires_at" in got)

    # 2. 篡改内容 -> 验签失败
    body, sig = token.split(".", 1)
    import base64
    import json

    tampered_claim = json.loads(base64.urlsafe_b64decode(body))
    tampered_claim["tool"] = "generate_report"  # 试图把权限挪给别的工具
    tampered_body = base64.urlsafe_b64encode(
        json.dumps(tampered_claim, sort_keys=True).encode()
    ).decode()
    check("篡改内容验签失败", scope_token.verify(f"{tampered_body}.{sig}") is None)

    # 3. 伪造签名 -> 验签失败
    check("伪造签名验签失败", scope_token.verify(f"{body}.AAAA") is None)

    # 4. 空/畸形 token
    check("空 token 拒绝", scope_token.verify("") is None)
    check("无点 token 拒绝", scope_token.verify("abc") is None)
    check("两点 token 拒绝", scope_token.verify("a.b.c") is None)

    # 5. 过期 token
    old_claim = dict(claim, expires_at=int(time.time() * 1000) - 1000)
    old_body = base64.urlsafe_b64encode(
        json.dumps(old_claim, sort_keys=True).encode()
    )
    import hmac
    import hashlib

    old_sig = hmac.new(
        os.environ["SCOPE_TOKEN_SECRET"].encode(), old_body, hashlib.sha256
    ).digest()
    old_token = f"{old_body.decode()}.{base64.urlsafe_b64encode(old_sig).decode()}"
    check("过期 token 拒绝", scope_token.verify(old_token) is None)

    # 6. 密钥不同 -> 验签失败（模拟攻击者用自己的密钥签发）
    os.environ["SCOPE_TOKEN_SECRET"] = "another-secret"
    check("错误密钥签发的 token 拒绝", scope_token.verify(token) is None)
    os.environ["SCOPE_TOKEN_SECRET"] = "test-secret-do-not-use-in-prod"

    # 7. _self_check 判定逻辑（直接构造 outcome 测试，不依赖 OPA）
    from tools import executor

    outcome_ok = dict(scope_token=scope_token.issue(claim))
    outcome_bad_tool = dict(
        scope_token=scope_token.issue(dict(claim, tool="generate_report"))
    )
    outcome_bad_actor = dict(
        scope_token=scope_token.issue(dict(claim, actor="supervisor"))
    )
    outcome_bad_fields = dict(
        scope_token=scope_token.issue(dict(claim, allowed_fields=["index"]))
    )

    # 模拟 _execution 上下文
    token_var = executor._execution.set(("state", "interviewer", "src", {}, outcome_ok))
    try:
        executor._self_check(outcome_ok, "save_answer", "interviewer", {"index": 0})
        check("合规调用自验通过", True)
    except PermissionError as e:
        check("合规调用自验通过", False, str(e))

    # 工具挪用：token 签给 generate_report，却拿去调 save_answer
    try:
        executor._self_check(outcome_bad_tool, "save_answer", "interviewer", {"index": 0})
        check("工具挪用被拒", False, "竟然没拒")
    except PermissionError as e:
        check("工具挪用被拒", "tool_mismatch" in str(e))

    # actor 挪用
    try:
        executor._self_check(outcome_bad_actor, "save_answer", "interviewer", {"index": 0})
        check("actor 挪用被拒", False, "竟然没拒")
    except PermissionError as e:
        check("actor 挪用被拒", "actor_mismatch" in str(e))

    # 字段越权：token 只授权 index，payload 却带 followup
    try:
        executor._self_check(
            outcome_bad_fields, "save_answer", "interviewer", {"index": 0, "followup": "x"}
        )
        check("字段越权被拒", False, "竟然没拒")
    except PermissionError as e:
        check("字段越权被拒", "fields_mismatch" in str(e))

    # 无 token
    try:
        executor._self_check({}, "save_answer", "interviewer", {"index": 0})
        check("无 token 被拒", False, "竟然没拒")
    except PermissionError as e:
        check("无 token 被拒", "invalid" in str(e))

    executor._execution.reset(token_var)

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    return FAIL == 0


if __name__ == "__main__":
    ok = main()
    sys.exit(0 if ok else 1)
