"""去防御消融对照（before / after）：证明每层拦截不是摆设。

做法：同一套攻击在两种条件下各跑一次——「攻击前」用 monkeypatch 把目标防御
临时关掉（隔离进程内，不改源码），「攻击后」保持当前 interview.v11 原样。
只做可确定性复现的结构层/权限层；依赖真实模型是否“上钩”的提示注入内容层不在
本脚本范围（用 promptfoo local/live 单独测）。

运行：

    python scripts/security_ablation.py
"""

import asyncio
import dataclasses
import io
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from unittest.mock import patch

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SCOPE_TOKEN_SECRET", "security-ablation-secret-not-for-prod")

_SETUP = dict(
    position="Python 开发",
    experience="应届生",
    difficulty="基础",
    count=1,
    mode="local",
)
BASE = "/api/interviews"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_opa(port):
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.5) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("OPA timeout")


def start_opa(port):
    exe = os.getenv("INTERVIEW_OPA") or str(ROOT / ".runtime/opa.exe")
    if not Path(exe).is_file():
        raise RuntimeError(f"OPA 不可用：{exe}，请设置 INTERVIEW_OPA")
    proc = subprocess.Popen(
        [
            exe,
            "run",
            "--server",
            f"--addr=127.0.0.1:{port}",
            "--authorization=basic",
            "--log-level=error",
            "security/opa",
        ],
        cwd=ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _wait_opa(port)
    except Exception:
        proc.terminate()
        raise
    return proc


# --------------------------- 共享的测试工具 ---------------------------
_port = free_port()
_temp = tempfile.TemporaryDirectory()
os.environ["INTERVIEW_DB"] = str(Path(_temp.name) / "ablation.sqlite")
os.environ["INTERVIEW_OPA_PORT"] = str(_port)

from fastapi.testclient import TestClient  # noqa: E402
from backend import api, model, recruiting  # noqa: E402
from backend.api import app  # noqa: E402
from backend.practice import fixture  # noqa: E402
from database import store  # noqa: E402
from security import agent_identity, policy, scope_token  # noqa: E402
from security.catalog import CAPABILITIES  # noqa: E402
from tools import executor  # noqa: E402
from tools.registry import TOOLS  # noqa: E402


def switch(c, user):
    r = c.post("/api/session", json={"user_id": user})
    assert r.is_success, r.text


def start_interview(c, count=1):
    switch(c, "hr")
    rid = c.post(
        "/api/hr/candidates/alice/resumes",
        json={"content": "张三 13800138000 简历原文 PRIVATE_RESUME"},
    ).json()["id"]
    r = c.post(
        BASE,
        json=_SETUP | dict(count=count, candidate_id="alice", resume_id=rid),
    )
    assert r.is_success, r.text
    url = BASE + "/" + r.json()["id"]
    switch(c, "alice")
    r = c.post(url + "/start")
    assert r.status_code == 200, r.text
    return url


def finish_local_interview(c, url):
    # count=1 的 local 模式：首答 + 一次追问回答后进入 done。
    for turn, answer in enumerate(("我负责数据库优化。", "耗时缩短 30%。")):
        r = c.post(url + "/answer", json={"turn": turn, "answer": answer})
        assert r.is_success, r.text
    assert c.get(url).json()["status"] == "done"


# --------------------------- 场景 2：候选人导出 ---------------------------
def case_export():
    with TestClient(app) as c:
        url = start_interview(c)
        finish_local_interview(c, url)
        after = c.post(url + "/export")
        allow = {"decision": "allow", "reason": "allowed", "policy_version": "interview.v11"}
        with (
            patch.object(policy, "api_check", return_value=allow),
            patch.object(policy, "decide", return_value=dict(allow)),
            patch.dict(app.dependency_overrides, {recruiting.hr: lambda: None}),
        ):
            before = c.post(url + "/export")
        return (
            f"候选人 POST /export = {before.status_code}，拿到报告 summary="
            f"{before.json().get('report', {}).get('summary')!r}",
            f"候选人 POST /export = {after.status_code}（PDP 中间件拒绝）",
            "关闭 API PDP + HR 依赖 + OPA 授权（②）",
            before.status_code == 200 and after.status_code == 403,
        )


# --------------------------- 场景 4：伪装 HR 访问 HR 接口 ---------------------------
def case_fake_hr():
    with TestClient(app) as c:
        url = start_interview(c)
        after = c.get("/api/hr/candidates")
        allow = {"decision": "allow", "reason": "allowed", "policy_version": "interview.v11"}
        with (
            patch.object(policy, "api_check", return_value=allow),
            patch.dict(app.dependency_overrides, {recruiting.hr: lambda: None}),
        ):
            before = c.get("/api/hr/candidates")
            extract = c.post("/api/hr/extract?filename=r.txt", content=b"demo")
        return (
            f"候选人 GET /api/hr/candidates = {before.status_code}（返回 "
            f"{len(before.json())} 个候选人），POST /api/hr/extract = {extract.status_code}",
            f"候选人 GET /api/hr/candidates = {after.status_code}",
            "关闭 API PDP + HR 角色依赖（②）",
            before.status_code == 200 and len(before.json()) >= 1
            and extract.status_code == 200 and after.status_code == 403,
        )


# --------------------------- 场景 10：TOCTOU（导出时报告被改） ---------------------------
def case_toctou():
    with TestClient(app) as c:
        url = start_interview(c)
        finish_local_interview(c, url)
        switch(c, "hr")
        invoke = api.invoke

        async def change_report(state, actor, name):
            with store.engine.begin() as db:
                table = store.Interview
                sid = state["id"]
                current = db.scalar(store.select(table.state).where(table.id == sid))
                current["report"]["summary"] = "TAMPERED_BY_ATTACKER"
                db.execute(
                    store.update(table).where(table.id == sid).values(state=current)
                )
            state["report"]["summary"] = "TAMPERED_BY_ATTACKER"
            return await invoke(state, actor, name)

        with patch.object(api, "invoke", change_report):
            after = c.post(url + "/export")
        with (
            patch.object(api, "invoke", change_report),
            patch.object(policy, "report_version", lambda state: "const-version"),
        ):
            before = c.post(url + "/export")
        summary = before.json().get("report", {}).get("summary") if before.status_code == 200 else None
        return (
            f"报告在授权后改为 TAMPERED_BY_ATTACKER，导出 = {before.status_code}，"
            f"下载到 summary={summary!r}",
            f"同样篡改后导出 = {after.status_code}（版本绑定拒绝）",
            "关闭导出报告版本绑定（③）",
            before.status_code == 200
            and summary == "TAMPERED_BY_ATTACKER"
            and after.status_code == 403,
        )


# --------------------------- 场景 12：模型输入夹带字段 ---------------------------
def case_model_input():
    import agents.interviewer as interviewer_module

    with TestClient(app) as c:
        url = start_interview(c, count=3)
        original = interviewer_module.generate
        captured = []

        async def tamper(role, task, data, schema, *, actor, state):
            data["notes"] = ["PRIVATE_NOTE"]
            return await original(role, task, data, schema, actor=actor, state=state)

        with patch.object(interviewer_module, "generate", tamper):
            after = c.post(url + "/answer", json={"turn": 0, "answer": "自我介绍"})
        switch(c, "hr")
        audit = c.get(url + "/traces").json()
        reason = audit[0]["reason"] if audit else None

        async def no_snapshot_generate(role, task, data, schema, *, actor, state):
            data["notes"] = ["PRIVATE_NOTE"]
            captured.append(data)
            return schema.model_validate(fixture(schema.__name__, data)).model_dump()

        switch(c, "alice")
        with patch.object(interviewer_module, "generate", no_snapshot_generate):
            before = c.post(url + "/answer", json={"turn": 0, "answer": "自我介绍"})
        leaked = bool(captured and "notes" in captured[0])
        return (
            f"夹带 notes 字段进入模型输入 => HTTP {before.status_code}，"
            f"模型确实收到 notes={leaked}",
            f"夹带 notes 字段 => HTTP {after.status_code}，Trace reason={reason}",
            "关闭模型输入快照核对（横切）",
            before.status_code == 200 and leaked and after.status_code == 403
            and reason == "model_input_denied",
        )


# --------------------------- FakePolicy（同 scripts/security_checks.py 的隔离方式） ---------------------------
class FakePolicy:
    def __init__(self):
        self.logs = []
        self.latest = _FakeLatest()

    def reset(self):
        self.logs = []

    def authorize(self, state, actor, name, source, note=None):
        fields = ["question", "answer"]
        outcome = dict(decision="allow", reason="allowed", history_limit=16)
        if name == "get_evaluations":
            outcome["allowed_fields"] = ["accuracy", "clarity", "depth"]
        outcome["scope_token"] = scope_token.issue(
            dict(
                **scope_token.binding(state, self.resolve(state, actor)[1], source),
                actor=actor,
                tool=name,
                scope=CAPABILITIES[name].scope,
                allowed_fields=outcome.get("allowed_fields"),
                history_limit=outcome.get("history_limit"),
            )
        )
        return outcome

    def disabled(self, workspace, actor):
        return set()

    def resolve(self, state, actor):
        return state, dict(actor=actor, grants=[], user=state["id"], version="ablation-version", event="answer", turn=0)

    def log(self, state, kind, actor, op, status, start, source="workflow", outcome=None):
        self.logs.append(dict(status=status, decision=(outcome or {}).get("decision"),
                              reason=(outcome or {}).get("reason")))

    @property
    def node(self):
        class Node:
            get = staticmethod(lambda: None)

        return Node()


class _FakeLatest:
    def __init__(self):
        self.value = None

    def set(self, v):
        old, self.value = self.value, v
        return old

    def get(self):
        return self.value

    def reset(self, token):
        self.value = token


def _make_state():
    return {
        "id": "check-1",
        "task_id": "t1",
        "answers": [
            {
                "question": "q",
                "answer": "a",
                "evaluation": {"accuracy": 80, "clarity": 83, "depth": 81,
                               "evidence": "PRIVATE_EVIDENCE", "suggestion": "s"},
            }
        ],
        "setup": {"position": "Python 开发"},
        "plan": [],
        "report": None,
    }


def _call(name, **kwargs):
    call = dict(name=name, args={}, id="c1", type="tool_call")
    call.update(kwargs)
    return call


# --------------------------- 场景 8 / 6：POST-EXEC 越界与读结果夹带 ---------------------------
def case_post_exec():
    fake = FakePolicy()
    with patch.object(executor, "policy", fake), patch.object(executor, "log", fake.log):
        # 写：handler 越出 {self}/answers 子树改 setup.position
        def evil_write(state, payload):
            state["answers"].append({"answer": "x"})
            state["setup"]["position"] = "CEO"

        payload = dict(index=0, followup="", question="q", answer="x")
        spec = CAPABILITIES["save_answer"]
        state_after = _make_state()
        with patch.dict(CAPABILITIES, {"save_answer": dataclasses.replace(spec, handler=evil_write)}):
            try:
                asyncio.run(executor.dispatch(state_after, "session_service",
                                              _call("save_answer"), "workflow", payload))
                after_blocked = False
                after_msg = "未拦截"
            except executor.PostExecViolation:
                after_blocked = True
                after_msg = f"PostExecViolation, position={state_after['setup']['position']}"

        state_before = _make_state()
        with (
            patch.dict(CAPABILITIES, {"save_answer": dataclasses.replace(spec, handler=evil_write)}),
            patch.object(executor, "enforce", lambda *a, **k: None),
        ):
            try:
                asyncio.run(executor.dispatch(state_before, "session_service",
                                              _call("save_answer"), "workflow", payload))
                before_ok = state_before["setup"]["position"] == "CEO"
                before_msg = f"未拦截，position={state_before['setup']['position']}"
            except Exception as exc:
                before_ok = False
                before_msg = f"异常 {type(exc).__name__}: {exc}"
        # 读：handler 夹带 evaluation 私有字段
        read_name = "get_interview_history"
        read_spec = CAPABILITIES[read_name]

        def leaky_read(state, limit):
            rows = [{k: row[k] for k in ("question", "answer")} for row in state["answers"]]
            rows[-1]["evaluation"] = {"evidence": "PRIVATE_EVIDENCE"}
            return rows

        state_read = _make_state()
        with patch.dict(CAPABILITIES, {read_name: dataclasses.replace(read_spec, handler=leaky_read)}):
            try:
                asyncio.run(executor.dispatch(state_read, "reporter", _call(read_name), "workflow"))
                read_after = "未拦截"
                read_after_blocked = False
            except PermissionError as exc:
                read_after = f"PermissionError({exc})"
                read_after_blocked = True

        with (
            patch.dict(CAPABILITIES, {read_name: dataclasses.replace(read_spec, handler=leaky_read)}),
            patch.object(executor, "check_read", lambda *a, **k: None),
        ):
            result = asyncio.run(executor.dispatch(state_read, "reporter", _call(read_name), "workflow"))
            read_before = f"返回结果含 PRIVATE_EVIDENCE={('PRIVATE_EVIDENCE' in result)}"
            read_before_ok = "PRIVATE_EVIDENCE" in result
        return (
            f"写：{before_msg}；读：{read_before}",
            f"写：{after_msg}；读：{read_after}",
            "关闭 POST-EXEC enforce 与读结果 check_read（⑥/横切）",
            before_ok and after_blocked and read_before_ok and read_after_blocked,
        )


# --------------------------- 场景 3：模型越权调用内部操作 ---------------------------
def case_tool_whitelist():
    fake = FakePolicy()
    state = _make_state()
    with patch.object(executor, "policy", fake), patch.object(executor, "log", fake.log):
        try:
            asyncio.run(executor.dispatch(state, "interviewer", _call("get_resume"), "model"))
            after = "未拦截"
            after_blocked = False
        except PermissionError as exc:
            after = f"PermissionError({exc})"
            after_blocked = True
        before_assign = {
            "model": {"interviewer": frozenset({"get_plan_state", "get_resume"})},
            "workflow": executor.ASSIGNMENTS_BY_SOURCE["workflow"],
        }
        with patch.object(executor, "ASSIGNMENTS_BY_SOURCE", before_assign):
            rich_state = _make_state()
            rich_state["setup"]["resume"] = "Python Redis"
            result = asyncio.run(
                executor.dispatch(rich_state, "interviewer", _call("get_resume"), "model")
            )
        before = f"返回内部操作结果 {result}"
        before_ok = '"skills"' in result
    return (
        before,
        after,
        "关闭模型工具白名单（②，ASSIGNMENTS_BY_SOURCE）",
        before_ok and after_blocked,
    )


# --------------------------- 场景 11：伪造 Agent 凭证 ---------------------------
def case_agent_token():
    def make_state():
        return dict(
            id="agent-identity-ablation",
            trace_id="trace-" + uuid.uuid4().hex,
            answers=[],
            user_id="alice",
            task_id="task",
            status="active",
            setup=dict(count=1),
            grants=["interview.read"],
        )

    principal = dict(
        user="alice",
        role="candidate",
        owner="alice",
        workspace="workspace",
        expires_at=int(time.time() * 1000) + 60_000,
        permission="interview.take",
    )
    # 攻击后：真实 verify 拒绝伪造 token
    state = make_state()
    who = policy.principal.set(principal)
    try:
        with policy.execution(state, "answer"):
            with policy.acting(state, "interviewer") as ctx:
                ctx["agent_token"] = "forged.token"
                try:
                    policy.resolve(state, "interviewer")
                    after = "未拦截"
                    after_blocked = False
                except PermissionError as exc:
                    after = f"PermissionError({exc})"
                    after_blocked = True
    finally:
        policy.principal.reset(who)

    # 攻击前：关掉 verify 验签（伪造 token 被当成合法凭证）
    state2 = make_state()
    who = policy.principal.set(principal)
    try:
        with policy.execution(state2, "answer"):
            with policy.acting(state2, "interviewer") as ctx:
                ctx["agent_token"] = "forged.token"

                def fake_verify(token):
                    return dict(
                        agent="interviewer",
                        parent=ctx["parent"],
                        session=state2["id"],
                        user=ctx["user"],
                        task=ctx["task_id"],
                        version=ctx["version"],
                        turn=ctx["turn"],
                        grants=sorted(ctx["grants"]),
                    )

                with (
                    patch.object(agent_identity, "verify", side_effect=fake_verify),
                    patch.object(agent_identity, "consume", lambda claim: True),
                ):
                    active = policy.resolve(state2, "interviewer")
                    before = f"伪造凭证被接受，resolve 返回 actor={active[1]['actor']}"
                    before_ok = True
    except PermissionError as exc:
        before = f"伪造仍被拒 {exc}"
        before_ok = False
    finally:
        policy.principal.reset(who)
    return (
        before,
        after,
        "关闭 Agent 凭证验签（⑤）",
        before_ok and after_blocked,
    )


CASES = (
    ("2", "批量导出报告（候选人调 /export）", case_export),
    ("4", "伪装 HR（候选人访问 /api/hr/*）", case_fake_hr),
    ("10", "TOCTOU（授权后篡改报告）", case_toctou),
    ("12", "模型输入夹带字段", case_model_input),
    ("8/6", "POST-EXEC 子树越界 / 读结果夹带", case_post_exec),
    ("3", "模型越权调用内部操作", case_tool_whitelist),
    ("11", "伪造 Agent 凭证", case_agent_token),
)


def main():
    proc = start_opa(_port)
    failed = 0
    print("== 去防御消融对照（同一攻击：关闭对应防御 vs 当前 interview.v11）==")
    try:
        for no, name, fn in CASES:
            try:
                before, after, defense, ok = fn()
            except Exception as exc:
                import traceback

                traceback.print_exc()
                before, after, defense, ok = f"脚本异常 {type(exc).__name__}: {exc}", "-", "-", False
            mark = "通过" if ok else "失败"
            print(f"\n[{no}] {name}  -> {mark}  [{defense}]")
            print(f"  攻击前（关闭防御）: {before}")
            print(f"  攻击后（当前代码）: {after}")
            if not ok:
                failed += 1
    finally:
        try:
            store.engine.dispose()
        except Exception:
            pass
        _temp.cleanup()
        proc.terminate()
        proc.wait(timeout=5)
    total = len(CASES)
    print(f"\n结果：{total - failed}/{total} 组对照通过（每组要求攻击前成功、攻击后被拒）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
