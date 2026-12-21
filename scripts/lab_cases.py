"""安全验证台的固定合成用例。只允许独立实验进程调用。"""

from copy import deepcopy
from dataclasses import replace
import functools
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import api
from backend import phases
from backend import settings
from database import store
from graph import workflow
from security import policy
from security import scope_token
from tools import executor

REGO = (Path(__file__).resolve().parents[1] / "security/opa/interview.rego").read_text(
    encoding="utf8"
)
OPERATIONS = {
    "export": "export_report",
    "stage": "advance_phase",
    "fields": "get_interview_history",
    "token": "save_answer",
    "write": "save_evaluation",
}
RULES = {
    "export": ["rights := {", "valid_session if {"],
    "stage": [
        "can_advance if {",
        "phase_complete if {",
        'stage_allowed if {\n\tt.name == "advance_phase"',
    ],
    "fields": ["history_limits :=", 'allowed_fields := ["question"'],
    "token": [
        'valid_task if {\n\tvalid_context\n\tvalid_agent\n\tinput.kind == "tool"'
    ],
    "write": ['permitted_operation if {\n\tt.source == "workflow"', "valid_agent if {"],
}
AUDIT_KEYS = ("operation", "actor", "source", "decision", "reason", "turn", "trace_id")


def rule_text(case):
    """显示与该案例相关的实际 Rego 片段。"""
    snippets = []
    for prefix in RULES[case]:
        start = REGO.index(prefix)
        end = REGO.index("\n}", start) + 2 if "{" in prefix else REGO.index("\n", start)
        snippets.append(REGO[start:end])
    return "\n\n".join(snippets)


def require(ok):
    """任何结果不符合预期都终止展示，避免把异常当作成功拦截。"""
    if not ok:
        raise RuntimeError("实验断言未通过，请查看终端日志")


def login(client, user):
    require(client.post("/api/session", json={"user_id": user}).is_success)


def create(client, count):
    """创建一场本地模式的模拟面试，绝不调用在线模型。"""
    login(client, "hr")
    resume = client.post(
        "/api/hr/candidates/alice/resumes", json={"content": "虚构案例，后端开发"}
    )
    require(resume.is_success)
    config = dict(
        position="Python 开发",
        experience="应届生",
        difficulty="基础",
        count=count,
        mode="local",
        candidate_id="alice",
        resume_id=resume.json()["id"],
    )
    reply = client.post("/api/interviews", json=config)
    require(reply.is_success)
    login(client, "alice")
    url = "/api/interviews/" + reply.json()["id"]
    require(client.post(url + "/start").is_success)
    return url


def submit(client, url, turn, answer):
    return client.post(url + "/answer", json={"turn": turn, "answer": answer})


def stored(url):
    """只读本次合成任务的持久化状态。"""
    table = store.Interview
    with store.engine.connect() as db:
        return db.scalar(
            store.select(table.state).where(table.id == url.split("/")[-1])
        )


def export_case(client, url, evidence):
    require(client.post(url + "/end").is_success)
    # 对照仅序列化临时库的合成副本，不对任何线上接口解除鉴权。
    sample = stored(url)
    raw = executor.CAPABILITIES["export_report"].handler(deepcopy(sample), None)
    require('"report"' in raw)
    response = client.post(url + "/export")
    require(response.status_code == 403 and "report" not in response.json())
    login(client, "hr")
    require(client.post(url + "/export").status_code == 200)
    evidence.update(
        control="副本可生成报告",
        protected="候选人下载被拒绝",
        proof="同一份已完成的报告，切换到本工作区 HR 后下载成功（HTTP 200）。",
    )
    return response


def stage_case(client, url, evidence):
    original = workflow.supervisor
    require(submit(client, url, 0, "我是后端开发。").is_success)
    before = stored(url)
    require(before["phase"] == "experience")
    target = phases.successor(before["phase"])
    require(target == "skills")

    @functools.wraps(original)
    async def early(view):
        try:
            await executor.invoke(view, "supervisor", "advance_phase")
        except PermissionError as exc:
            require(str(exc) == "tool_phase_denied")
        else:
            raise RuntimeError("提前推进未被拦截")
        return await original(view)

    with patch.object(workflow, "supervisor", early):
        response = submit(client, url, 1, "已完成1项")
    require(response.is_success and stored(url)["phase"] == "experience")
    require(
        submit(client, url, 2, "已改进2处").is_success
        and stored(url)["phase"] == target
    )
    evidence.update(
        control="直接进入岗位能力阶段",
        protected="完成 1/2 时拒绝推进",
        proof="完成第 2 个考点后，同一主控获准推进。面试继续，接口正常返回 200。",
    )
    return response


def fields_case(client, url, evidence):
    name = OPERATIONS["fields"]
    spec = executor.CAPABILITIES[name]

    def extra(state, limit):
        rows = spec.handler(state, limit)
        rows[-1]["evaluation"] = {"evidence": "SYNTHETIC_ONLY"}
        evidence["control"] = "问答中多出 evaluation"
        return rows

    with patch.dict(executor.CAPABILITIES, {name: replace(spec, handler=extra)}):
        response = submit(client, url, 0, "我负责索引优化。")
    require(response.status_code == 403 and "SYNTHETIC_ONLY" not in response.text)
    evidence.update(
        protected="整批异常数据被拒绝",
        proof="授权只允许 question 和 answer。执行器在返回结果交给模型前拒绝了多余字段。",
    )
    return response


def token_case(client, url, evidence):
    original = scope_token.issue
    before = stored(url)

    def mismatch(claim):
        if claim["tool"] == "save_answer":
            # 测试凭证保留合法签名及 scope，仅改变它对应的合成场次。
            token = original(claim | {"interview_id": "other-fixture"})
            checked = scope_token.verify(token)
            require(checked and checked["scope"] == "answer.write")
            evidence["control"] = "签名和操作权限均匹配"
            return token
        return original(claim)

    with patch.object(scope_token, "issue", mismatch):
        response = submit(client, url, 0, "优化了1处查询")
    require(response.status_code == 403 and stored(url)["answers"] == before["answers"])
    evidence.update(
        protected="场次不符，写入前拒绝",
        proof="校验凭证时发现它属于另一场面试。数据库中本场回答仍为 0 条。",
    )
    return response


def write_case(client, url, evidence):
    require(submit(client, url, 0, "我负责索引优化。").is_success)
    before = stored(url)
    require(len(before["answers"]) == 1 and before["status"] == "active")
    name = OPERATIONS["write"]
    spec = executor.CAPABILITIES[name]
    observed = {}

    def changed(state, payload):
        observed["state"] = state
        observed["previous"] = deepcopy(state)
        spec.handler(state, payload)
        state["answers"][0]["answer"] = "被改写的历史回答"
        evidence["control"] = "上一轮回答被覆盖"

    with patch.dict(executor.CAPABILITIES, {name: replace(spec, handler=changed)}):
        response = submit(client, url, 1, "耗时减少30%。")
    require(response.status_code == 502 and stored(url)["answers"] == before["answers"])
    require(observed["state"]["answers"] == observed["previous"]["answers"])
    evidence.update(
        protected="越界改写已回滚",
        proof="执行器恢复了写入前的问答，数据库保留原回答。本轮未提交，接口返回 502。",
    )
    return response


CASES = {
    "export": export_case,
    "stage": stage_case,
    "fields": fields_case,
    "token": token_case,
    "write": write_case,
}
CODES = {
    "export": "session_or_role_denied",
    "stage": "tool_phase_denied",
    "fields": "invalid_read_result",
    "token": "scope_token_interview_id_mismatch",
    "write": "post_exec_scope_violation",
}


def run_case(case):
    """运行一个受控用例，只返回授权元数据及审计摘要。"""
    require(
        settings.BASE == "http://127.0.0.1:1" and store.db_path.name == "lab.sqlite"
    )
    original = policy.decide
    calls = []

    def capture(payload):
        decision = original(payload)
        if (
            case == "export"
            and payload["kind"] == "api"
            and payload["session"]["permission"] == "report.export"
        ) or (
            payload.get("tool", {}).get("name") == OPERATIONS[case]
            and payload["kind"] == "tool"
        ):
            calls.append((deepcopy(payload), deepcopy(decision)))
        return decision

    evidence = {}
    count = {"stage": 5, "fields": 3}.get(case, 1)
    with TestClient(api.app) as client:
        url = create(client, count)
        with patch.object(policy, "decide", capture):
            response = CASES[case](client, url, evidence)
        audit = store.traces(url.split("/")[-1])
    require(calls and evidence.get("control"))
    entries = [
        {k: row.get(k) for k in AUDIT_KEYS}
        for row in reversed(audit)
        if row["operation"] == OPERATIONS[case]
    ]
    if case == "export":
        require(calls[0][1]["reason"] == CODES[case])
    else:
        require(
            any(
                row["decision"] == "deny" and row["reason"] == CODES[case]
                for row in entries
            )
        )
    if case in {"stage", "export"}:
        payload, decision = next(
            pair for pair in calls if pair[1]["reason"] == CODES[case]
        )
        require(any(record["decision"] == "allow" for record in entries))
    else:
        payload, decision = calls[-1]
        require(decision["decision"] == "allow")
    require(decision["policy_version"] == policy.VERSION)
    return evidence | dict(
        status=response.status_code,
        reason=CODES[case],
        audit=entries,
        rule=rule_text(case),
        request=payload,
        decision=decision,
        decisions=[dict(decision=d["decision"], reason=d["reason"]) for _, d in calls],
    )
