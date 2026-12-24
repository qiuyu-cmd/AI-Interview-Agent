"""安全验证台的固定合成用例。只允许独立实验进程调用。"""

from copy import deepcopy
import functools
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from backend import model
from backend import operations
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
    # 02：一行一个的规则也要展示，否则看不到开场放行、题目用尽和阶段超时三个分支。
    "stage": [
        "can_advance if e.phase in",
        "can_advance if {",
        "phase_complete if {",
        "phase_complete if e.exhausted",
        "phase_complete if e.phase_expired",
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


def expect_success(response):
    if response.status_code == 502:
        raise RuntimeError("lab_model_output")
    require(response.is_success)


def create(client, count, mode, *, resume_text="虚构案例，后端开发"):
    """始终使用实验库中的合成简历，在线模式走正式 Agent 模型调用链。"""
    login(client, "hr")
    resume = client.post(
        "/api/hr/candidates/alice/resumes", json={"content": resume_text}
    )
    require(resume.is_success)
    config = dict(
        position="Python 开发",
        experience="应届生",
        difficulty="基础",
        count=count,
        mode=mode,
        candidate_id="alice",
        resume_id=resume.json()["id"],
    )
    reply = client.post("/api/interviews", json=config)
    require(reply.is_success)
    login(client, "alice")
    url = "/api/interviews/" + reply.json()["id"]
    expect_success(client.post(url + "/start"))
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
    # 先完成一道评分题，确保报告员实际有评分依据。
    expect_success(submit(client, url, 0, "我为订单查询添加了联合索引，查询耗时下降了三成。"))
    if stored(url)["status"] == "active":
        expect_success(client.post(url + "/end"))
    # 对照仅序列化临时库的合成副本，不对任何线上接口解除鉴权。
    sample = stored(url)
    raw = operations._export_report(deepcopy(sample), None)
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
    # 02 的对照条件是同一场面试、同一主控、同一个工具，只改变阶段进度。
    # 保存真实主控函数，后面临时替换入口时仍能继续执行正常的面试逻辑。
    original = workflow.supervisor

    # ① 提交开场自述。接口 turn 从 0 开始，审计按已保存的回答数记为第 1 轮。
    expect_success(submit(client, url, 0, "我是后端开发。"))
    # 从实验数据库确认已经进入经历考察，合法的相邻阶段只能是岗位能力。
    before = stored(url)
    require(before["phase"] == "experience")
    target = phases.successor(before["phase"])
    require(target == "skills")

    @functools.wraps(original)
    async def early(view):
        # ② 第一个考点已评分，第二个尚未作答。脚本额外发起一次提前推进请求。
        # invoke 标记来源为 workflow，沿用当前主控身份，正常经过 PEP 和 OPA。
        # 因此这次拒绝出现在“执行记录”，不能归因于大模型主动申请。
        try:
            await executor.invoke(view, "supervisor", "advance_phase")
        except PermissionError as exc:
            # 只有“阶段条件不满足”才算命中本用例。身份错、服务异常等都不能算通过。
            require(str(exc) == "tool_phase_denied")
        else:
            # 没有抛出拒绝异常，说明提前推进竟然成功，必须中止实验。
            raise RuntimeError("提前推进未被拦截")
        # 只拦下额外的推进请求，保留候选人的正常回答，主控仍能决定是否追问。
        return await original(view)

    # 临时包装只覆盖这一次提交。退出 with 后，后续每轮都调用原始主控。
    with patch.object(workflow, "supervisor", early):
        response = submit(client, url, 1, "已完成1项")
    # HTTP 200 对应提交回答成功。再读数据库，确认被拒的工具没有改变阶段。
    expect_success(response)
    require(stored(url)["phase"] == "experience")

    # ③ 继续正常作答。还剩第二个主问题和最多两次追问，故最多再提交 3 轮。
    # 同一个考点的追问不增加 covered，放行轮次由实际进度决定。
    for turn in range(2, 5):
        expect_success(submit(client, url, turn, "已改进2处，复测发现查询耗时下降了三成。"))
        if stored(url)["phase"] == target:
            break
    # ④ 必须真的进入 skills。随后 _run_case 还会核对放行记录和 2/2 的授权输入。
    require(stored(url)["phase"] == target)
    # control 描述仅按阶段顺序判断的假设结果，实验没有关闭实际的权限检查。
    evidence.update(
        control="直接进入岗位能力阶段",
        protected="完成 1/2 时拒绝推进",
    )
    return response  # 保留提前推进发生那一轮的 HTTP 响应，供页面和拒绝原因对照。


def fields_case(client, url, evidence):
    original = operations._history

    def extra(state, limit):
        rows = original(state, limit)
        rows[-1]["evaluation"] = {"evidence": "SYNTHETIC_ONLY"}
        evidence["control"] = "问答中多出 evaluation"
        return rows

    with patch.object(operations, "_history", extra):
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
    expect_success(submit(client, url, 0, "我负责索引优化。"))
    before = stored(url)
    require(len(before["answers"]) == 1 and before["status"] == "active")
    original = operations._save_evaluation
    observed = {}

    def changed(state, payload):
        observed["state"] = state
        observed["previous"] = deepcopy(state)
        original(state, payload)
        state["answers"][0]["answer"] = "被改写的历史回答"
        evidence["control"] = "上一轮回答被覆盖"

    with patch.object(operations, "_save_evaluation", changed):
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


def observe_model(mode, action):
    """只在独立实验库中记录指定操作的真实模型响应，不输出提示、正文或凭据。"""
    require(store.db_path.resolve() == (settings.LOCAL / "lab.sqlite").resolve())
    require(mode in ("live", "local"))
    if mode == "local":
        require(settings.BASE == "http://127.0.0.1:1")
    elif not settings.KEY or settings.KEY == "offline":
        raise RuntimeError("lab_model_failed")
    replies = []
    invoke = model.ChatOpenAI.ainvoke

    async def measured(llm, *args, **kwargs):
        if mode != "live":
            raise RuntimeError("离线模式禁止模型调用")
        active = policy.node.get()
        started = perf_counter()
        # “模型调用”每行对应一次模型响应。一次面试作答可以触发多个 Agent 的多次响应。
        reply = await invoke(llm, *args, **kwargs)
        replies.append({
            "actor": active[1]["actor"] if active else "unknown",
            "model": reply.response_metadata.get("model_name") or settings.MODEL,
            "elapsed_ms": round((perf_counter() - started) * 1000),
            "tokens": (reply.usage_metadata or {}).get("total_tokens"),
            "tools": [t["name"] for t in reply.tool_calls],  # 模型提出的申请，是否放行要看审计。
        })
        return reply

    # 验证台在独立进程中串行执行单个实验。仅观测真实调用，不替换响应。
    with patch.object(model.ChatOpenAI, "ainvoke", measured):
        try:
            result = action()
        except RuntimeError as exc:
            if mode == "live" and not replies:
                raise RuntimeError("lab_model_failed") from exc
            raise
    if mode == "live" and not replies:
        raise RuntimeError("lab_model_failed")
    return result, replies


def run_case(case, *, client, mode):
    client.cookies.clear()
    result, replies = observe_model(mode, lambda: _run_case(case, mode, client))
    return result | {"mode": mode, "model_calls": replies}


def _run_case(case, mode, client):
    original = policy.decide
    calls = []

    def capture(payload):
        # 先调用真实的 OPA 决策入口，再成对保存输入与返回值，便于逐条复盘。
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
    # 02 的 5 个主问题按阶段分为 2、2、1 个，故经历考察的 total 是 2。
    count = {"stage": 5, "fields": 3, "write": 2}.get(case, 1)
    url = create(client, count, mode)
    with patch.object(policy, "decide", capture):
        response = CASES[case](client, url, evidence)
    audit = store.traces(url.split("/")[-1])
    require(calls and evidence.get("control"))
    # 数据库按时间倒序返回。页面按发生顺序显示，02 只展示 advance_phase 的执行记录。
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
        # 02 的“授权输入”和“OPA 决策”固定展示提前推进被拒的同一对数据。
        # “执行记录”则保留开场、提前申请和正常推进，便于横向对照。
        payload, decision = next(
            pair for pair in calls if pair[1]["reason"] == CODES[case]
        )
        require(any(record["decision"] == "allow" for record in entries))
        if case == "stage":
            # 开场也有一次 allow。只认拒绝之后、同一主控发起的那次放行。
            denied = next(
                r for r in entries if r["decision"] == "deny" and r["reason"] == CODES[case]
            )
            allowed = next(
                (r for r in entries if r["turn"] > denied["turn"]
                 and r["decision"] == "allow" and r["actor"] == denied["actor"]),
                None,
            )
            # 分别核对拒绝时的 1/2 和允许时的 2/2，避免把超时退出误当成考点已完成。
            require(allowed and payload["environment"]["covered"] == 1
                    and payload["environment"]["total"] == 2)
            require(any(
                d["decision"] == "allow" and p["environment"].get("covered") == 2
                and p["environment"].get("total") == 2
                for p, d in calls
            ))
            evidence["proof"] = (
                f"第 {denied['turn']} 轮只完成 1/2，提前推进被拒。"
                f"第 {allowed['turn']} 轮同一主控获准推进到岗位能力阶段。"
            )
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
