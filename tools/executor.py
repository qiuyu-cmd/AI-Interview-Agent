"""所有工具调用的唯一执行入口（PEP）。

工作流内部调用与模型自主调用共用 dispatch 这一条管道：
入口校验 → 策略授权 → 执行 handler → POST-EXEC 核对 → 审计落库，
任何调用都无法绕过。

出口层核对（POST-EXEC）是通用的，规则全部由注册表声明驱动：
1. 子树核对：写工具的实际改动路径必须落在 resource.pattern 声明的
   子树内（只读工具不许改任何状态）；
2. 字段契约：写工具的 payload 只允许声明字段进入 state（防字段级
   注入，如借 save_answer 塞入任意键）；
3. 增量核对：用脏路径追踪替代全量深拷贝，只比较声明子树；
4. 补偿钩子：副作用不可回滚（external/host）时，越界后调用注册的
   补偿动作而不是假装回滚成功。
违规即回滚状态、记 deny 并留审计痕迹；新增工具自动被覆盖。

执行链路不经过 LangGraph 的 ToolNode：授权完成后直接调用注册表里的
handler，因此框架升级不会影响 PEP 的校验与审计逻辑。
CATALOG 仅保留用于模型侧的工具绑定（bind_tools 需要 schema 元数据）。
"""

import copy
import json
import time
import uuid

from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import ValidationError

from backend import phases
from backend.operations import EXPORT_FIELDS
from backend.schemas import NoteInput
from database.store import log
from security import policy
from security import scope_token
from security.catalog import CAPABILITIES
from security.catalog import WORKFLOW
from security.fields import HISTORY
from security.model_inputs import check_read
from security.provenance import stamp
from security.resources import Origin
from security.resources import SideEffect
from tools.registry import ADVANCE_PHASE
from tools.registry import END_INTERVIEW
from tools.registry import RECORD_NOTE
from tools.registry import REGISTRY
from tools.registry import TOOLS
from tools.registry import expected_note

ASSIGNMENTS_BY_SOURCE = {"model": TOOLS, "workflow": WORKFLOW}
MAX_TOOL_NAME_LOGGED = 100  # 审计日志中工具名的截断长度
MAX_PATH_SEGMENTS = 4  # 脏路径追踪的最大深度；更深的变化按父路径整体记


class Empty(BaseModel):
    """模型端不接受参数。业务参数仅由授权工作流提供。"""

    model_config = ConfigDict(extra="forbid")


def _segments(pattern):
    """把资源范围声明拆成 state 路径段："{self}/answers/last" → ("answers",)。

    "{self...}" 是会话绑定前缀，state 里没有对应的 "self" 键，业务数据
    直接挂在顶层（answers/plan/report/...），因此剥掉该前缀；
    "last" 是"末条记录"的选择器而非 state 键，同样剥掉；
    "bank" 这类静态段保持原样。
    """
    segments = []
    for part in pattern.split("/"):
        part = part.strip("{}")
        if part and part not in ("self", "last"):
            segments.append(part)
    return tuple(segments)


def _node(container, segments):
    """沿路径下钻；中途断裂（键缺失或类型不符）返回 None。"""
    node = container
    for seg in segments:
        if not isinstance(node, dict) or seg not in node:
            return None
        node = node[seg]
    return node


def _contract_violations(payload, contract):
    """payload 中超出字段契约的键（None 契约 = 不限制）。

    契约只约束字典型 payload；列表型 payload（如字段授权清单）由
    上层交集收窄逻辑负责，这里不做键检查。
    """
    if contract is None or not isinstance(payload, dict):
        return set()
    return set(payload) - set(contract)


def _dirty_paths(before, after, prefix=(), depth=0):
    """递归收集两个容器之间变化的路径（脏路径追踪，替代全量比较）。

    超过深度上限的容器整体作为一个脏路径，避免超深嵌套拖慢核对。
    """
    if before == after:
        return set()
    if not isinstance(before, dict) or not isinstance(after, dict):
        return {prefix}
    if depth >= MAX_PATH_SEGMENTS:
        return {prefix}
    changed = set()
    for key in set(before) | set(after):
        if key not in before or key not in after:
            changed.add(prefix + (key,))
        else:
            changed |= _dirty_paths(before[key], after[key], prefix + (key,), depth + 1)
    return changed


def _snapshot(state, spec):
    """写工具快照声明子树的父路径；只读工具深拷贝整个 state 作为基线。

    写工具的核对语义：父路径内容执行后必须与快照一致——写工具的合法
    效果是"把数据写入声明的资源"，父路径出现任何差异（声明资源被删/
    被换、兄弟键被改写）都算越界。资源内部的内容变化由字段契约约束。
    只读工具的核对规则是"任何变化都违规"，必须持有执行前的独立副本
    （引用比较会被 handler 的原地修改骗过）。
    会话级声明（{self}）的写工具快照整个 state。
    返回 (segments, snapshot)。
    """
    segments = _segments(spec.resource.pattern)
    if spec.side_effect is SideEffect.NONE or not segments:
        return segments, copy.deepcopy(state)
    parent = _node(state, segments[:-1]) if segments[:-1] else state
    return segments, copy.deepcopy(parent)


def _same_data(left, right):
    """比较 JSON 数据，区分布尔值与数值，防止 True 与 1 被判为相等。"""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_data(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same_data(a, b) for a, b in zip(left, right)
        )
    return left == right


def _expected_update(snapshot, name, payload):
    """用独立快照和原始参数计算每项操作唯一允许的状态变化。"""
    if name == "save_answer":
        row = stamp(payload, trusted=False)
        if "phase" in snapshot:
            row["phase"] = snapshot["phase"]
        return snapshot | {"answers": snapshot["answers"] + [row]}
    if name == "save_evaluation":
        rows = snapshot["answers"]
        if not rows or "evaluation" in rows[-1]:
            return None
        last = rows[-1] | {"evaluation": payload}
        return snapshot | {"answers": rows[:-1] + [last]}
    if name == RECORD_NOTE:
        return snapshot | {
            "notes": snapshot.get("notes", []) + [expected_note(snapshot)]
        }
    if name == ADVANCE_PHASE:
        return snapshot | {"phase": phases.successor(snapshot["phase"])}
    if name == END_INTERVIEW:
        return snapshot | {"status": "done"}
    if name == "save_interview_plan":
        return snapshot | {"plan": payload["topics"]}
    if name == "generate_report":
        return snapshot | {"report": payload}
    if name == "export_report":
        return snapshot
    return None


def _valid_export(snapshot, result):
    """只允许导出本次授权版本的指定字段，拒绝重复键或额外正文。"""
    expected = dict(
        task_id=snapshot.get("task_id"),
        candidate_id=snapshot.get("user_id"),
        candidate_name=snapshot.get("candidate_name"),
        position=snapshot["setup"]["position"],
        **{key: snapshot.get(key) for key in EXPORT_FIELDS},
        weights=snapshot["setup"].get("weights"),
    )
    return result == json.dumps(expected, ensure_ascii=False, indent=2)


def verify(before, after, name, payload):
    """POST-EXEC 通用核对：子树范围 + 字段契约，返回违规描述集合。

    每项违规是 (类别, 路径) 元组：类别为 "scope"（声明范围外的改动）
    或 "contract"（契约外字段）。空集合 = 合规。

    语义：写工具的授权范围 = 声明子树。执行前快照声明子树的父路径，
    执行后父路径必须与快照一致——父路径的任何差异（声明资源被删/被换、
    兄弟键被改写）都说明 handler 动了声明范围之外的东西。只读工具
    零容忍：整个 state 任何改动都违规。
    """
    spec = CAPABILITIES[name]
    segments = _segments(spec.resource.pattern)
    violations = set()
    # 1. 字段契约：声明了契约的工具，payload 不允许携带契约外的键。
    if spec.contract is not None:
        violations |= {
            ("contract", key) for key in _contract_violations(payload, spec.contract)
        }
    # 2. 子树核对。
    if spec.side_effect is SideEffect.NONE:
        # 只读工具：整个 state 都不许变。
        if not _same_data(before[1], after):
            violations.add(("scope", ()))
        return violations
    _, snapshot = before
    expected = _expected_update(snapshot, name, payload)
    if expected is None or not _same_data(expected, after):
        violations.add(("delta", segments))
    if not segments:
        # 会话级声明：授权范围就是整个 state，任何变化都是正常效果。
        return violations
    # 声明子树 = 父路径中除声明资源本身以外的部分。写工具的合法效果
    # 是"把数据写入声明资源"，因此核对时把声明资源从父路径中剔除，
    # 只比较其余兄弟键是否被改动；声明资源自身的删除/替换单独判断。
    parent_segments = segments[:-1]
    resource = segments[-1]
    parent_now = _node(after, parent_segments) if parent_segments else after
    if parent_now is None or not isinstance(snapshot, type(parent_now)):
        # 父路径被删除或替换：声明资源连同父结构一起被破坏，越界。
        violations.add(("scope", segments))
        return violations
    siblings_before = {k: v for k, v in snapshot.items() if k != resource}
    siblings_now = {k: v for k, v in parent_now.items() if k != resource}
    for path in _dirty_paths(siblings_before, siblings_now):
        # 兄弟键被改写：handler 动了声明范围之外的东西。
        violations.add(("scope", (resource,) + path))
    if resource not in parent_now:
        # 声明资源被整体删除：越界。
        violations.add(("scope", (resource,)))
    else:
        # 声明资源被替换成不同类型：越界。唯一豁免是 None → 容器
        # （首次写入），换成其他类型（如 str）同样是越界。
        resource_before = snapshot.get(resource)
        resource_now = parent_now[resource]
        if resource_before is None:
            if not isinstance(resource_now, (dict, list)):
                violations.add(("scope", (resource,)))
        elif not isinstance(resource_before, type(resource_now)):
            violations.add(("scope", (resource,)))
    return violations


class PostExecViolation(Exception):
    """POST-EXEC 核对发现副作用越界：状态已回滚，本次调用视为失败。"""


def _self_check(outcome, name, actor, payload, state, source):
    """工具侧自验 scope token：不信任上游转述，只信任验签后的凭证。

    Confused Deputy 防御的第二层：PEP 已经集中授权过，工具仍要用
    密码学凭证独立确认"这次调用确实被签给了我和这个 scope/字段"。
    验签失败、token 挪用（tool/actor 不符）、字段越权都直接拒绝。
    """
    token = outcome.get("scope_token")
    claim = scope_token.verify(token) if token else None
    if claim is None:
        raise PermissionError("scope_token_invalid")
    if claim.get("tool") != name:
        raise PermissionError("scope_token_tool_mismatch")
    if claim.get("actor") != actor:
        raise PermissionError("scope_token_actor_mismatch")
    if claim.get("scope") != CAPABILITIES[name].scope:
        raise PermissionError("scope_token_scope_mismatch")
    if name == RECORD_NOTE:
        if not state or claim.get("note_binding") != policy.note_binding(
            state, payload
        ):
            raise PermissionError("scope_token_note_mismatch")
    _, context = policy.resolve(state, actor)
    for key, expected in scope_token.binding(state, context, source).items():
        if type(claim.get(key)) is not type(expected) or claim[key] != expected:
            raise PermissionError(f"scope_token_{key}_mismatch")
    if name == "get_evaluations":
        fields = claim.get("allowed_fields")
        if not isinstance(fields, list) or not set(payload) <= set(fields):
            raise PermissionError("scope_token_fields_mismatch")
    if name == HISTORY:
        limit = claim.get("history_limit")
        if type(limit) is not int or not 0 < payload <= limit:
            raise PermissionError("scope_token_history_mismatch")
        if claim.get("allowed_fields") != outcome.get("allowed_fields"):
            raise PermissionError("scope_token_fields_mismatch")
    if isinstance(payload, dict) and claim.get("allowed_fields") is not None:
        extra = set(payload) - set(claim["allowed_fields"])
        if extra:
            raise PermissionError("scope_token_fields_mismatch")


def enforce(before, after, name, payload, outcome):
    """核对执行结果；越界即回滚状态、触发补偿、改写决策为 deny 并抛异常。

    - 可回滚副作用（internal/local）：直接恢复执行前快照；
    - 不可回滚副作用（external/host）：先调用注册的补偿动作再回滚，
      补偿失败不阻断回滚但会记入审计（compensation_failed）。
    审计中的违规项收敛为可读字符串，如 "contract:role" / "scope:answers"。
    """
    violations = verify(before, after, name, payload)
    if not violations:
        return
    spec = CAPABILITIES[name]
    segments, snapshot = before
    compensation_failed = False
    if spec.side_effect in (SideEffect.EXTERNAL, SideEffect.HOST) and spec.compensate:
        try:
            spec.compensate(snapshot)
        except Exception:  # 补偿失败不掩盖越界事实，但必须留痕。
            compensation_failed = True
    _rollback(after, segments, snapshot)  # 回滚到执行前快照，副作用不落地。
    outcome.update(
        decision="deny",
        reason="post_exec_scope_violation",
        violations=sorted(
            f"{kind}:{'/'.join(map(str, path)) if path else '*'}"
            for kind, path in violations
        ),
        compensation_failed=compensation_failed,
    )
    raise PostExecViolation(outcome["reason"])


def _rollback(state, segments, snapshot):
    """把声明子树的父路径恢复到快照（快照就是父路径的深拷贝）。

    父路径被删/被换时整体重建；否则逐键恢复，声明资源与兄弟键
    一起回到执行前状态。
    """
    if snapshot is None:
        return
    if not segments:
        state.clear()
        state.update(snapshot)
        return
    parent = _node(state, segments[:-1]) if segments[:-1] else state
    if parent is None or not isinstance(parent, dict):
        return  # 父路径已不存在，无法恢复（极端场景，留给绑定校验兜底）。
    parent.clear()
    parent.update(snapshot)


def make_tool(name: str) -> StructuredTool:
    """构造模型可见的参数描述，所有执行必须经过 dispatch。"""
    spec = REGISTRY.get(name)
    if not spec or not spec.enabled or spec.origin is not Origin.NONE:
        raise PermissionError("tool_not_available")

    def reject_direct_call():
        raise PermissionError("dispatch_required")

    return StructuredTool.from_function(
        reject_direct_call, name=name, description=spec.description, args_schema=Empty
    )


CATALOG = {
    name: make_tool(name)
    for name, spec in REGISTRY.items()
    if spec.enabled and spec.origin is Origin.NONE
}


def _read_access(actor: str, state: dict, assignments: dict) -> set[str]:
    """对来源白名单、任务授权和工作区限制取交集。"""
    if policy.node.get():
        state, context = policy.resolve(state, actor)
        grants = context["grants"]
    else:
        # 管理端预览不产生执行授权，执行时仍需绑定真实节点。
        grants = {spec.scope for spec in CAPABILITIES.values() if spec.enabled}
    blocked = policy.disabled(state.get("workspace"), actor)
    return {
        name
        for name in assignments.get(actor, ())
        if name not in blocked
        and CAPABILITIES[name].side_effect is SideEffect.NONE
        and CAPABILITIES[name].scope in grants
    }


def readable_names(actor: str, state: dict) -> set[str]:
    """返回节点允许使用的内部读取操作，不能用于模型绑定。"""
    return _read_access(actor, state, WORKFLOW)


def available(actor: str, state: dict) -> list[StructuredTool]:
    """只向模型绑定该身份明确获准的正式工具。"""
    return [CATALOG[name] for name in sorted(_read_access(actor, state, TOOLS))]


def _authorize(state, actor, name, source, payload):
    """仅为笔记携带已规范化的参数，不向策略层转交其他业务正文。"""
    if name == RECORD_NOTE:
        return policy.authorize(state, actor, name, source, payload)
    return policy.authorize(state, actor, name, source)


async def _run(state, actor, name, source, payload, outcome):
    """授权后的执行段：二次授权、字段收窄、token 自验、POST-EXEC 核对。"""
    try:
        current = _authorize(state, actor, name, source, payload)
    except PermissionError:
        outcome.update(policy.latest.get() or {})
        raise
    if name == HISTORY:
        # 入口和执行前的轮数上限取较小值，工作流参数不能扩大读取范围。
        payload = min(outcome["history_limit"], current["history_limit"])
        outcome["history_limit"] = payload
    if name == "get_evaluations":
        # 两次决策的字段授权取交集，只能收窄不能扩大。
        payload = [
            f for f in current["allowed_fields"] if f in outcome["allowed_fields"]
        ]
        outcome["allowed_fields"] = payload
    _self_check(outcome, name, actor, payload, state, source)
    before = _snapshot(state, CAPABILITIES[name])
    try:
        # 处理器只能拿到副本，避免篡改用于核对的原始参数。
        result = CAPABILITIES[name].handler(state, copy.deepcopy(payload))
        enforce(before, state, name, payload, outcome)
        if name == "export_report" and not _valid_export(before[1], result):
            raise PermissionError("invalid_export_result")
    except PostExecViolation:
        raise
    except Exception:
        _rollback(state, *before)
        reason = "note_write_failed" if name == RECORD_NOTE else "operation_failed"
        outcome.update(decision="deny", reason=reason)
        raise
    if CAPABILITIES[name].side_effect is SideEffect.NONE:
        active = policy.node.get()
        context = active[1].get("model_input") if active else None
        check_read(state, actor, name, outcome, result, context)
    elif name != "export_report" and result is not None:
        # 写操作没有读取权限，不能把写入结果当作读取内部状态的旁路。
        _rollback(state, *before)
        raise PermissionError("unexpected_write_result")
    return result


async def dispatch(state, actor, call, source, payload=None):
    """执行一次工具调用并记录审计。无论成败（含被拒绝）都会落日志。"""
    start = time.perf_counter()
    name = call["name"]
    status = "error"
    outcome = {}
    invocation = scope_token.invocation_id.set(uuid.uuid4().hex)
    decision_token = policy.latest.set(None)
    try:
        # 入口契约：参数必须为空且调用必须带 id，其余一律拒绝。
        if call.get("args") != {} or not call.get("id"):
            raise ValueError("unexpected_tool_arguments")
        # 仅评估工作流可传入笔记，工具名、来源和业务参数使用独立通道。
        if name == RECORD_NOTE and source == "workflow" and actor == "evaluator":
            try:
                payload = NoteInput.model_validate(payload).model_dump()
            except ValidationError:
                # 不把包含被拒原文的 Pydantic 异常传到审计或调用者。
                outcome.update(decision="deny", reason="invalid_note_arguments")
                raise PermissionError("invalid_note_arguments") from None
        elif name in REGISTRY and payload is not None:
            raise PermissionError("unexpected_tool_payload")
        state, _ = policy.resolve(state, actor)
        outcome.update(_authorize(state, actor, name, source, payload))
        if not CAPABILITIES[name].enabled:
            raise PermissionError("tool_disabled")
        # 即使策略误放行，模型也不能通过猜测内部操作名来调用业务服务。
        assignments = ASSIGNMENTS_BY_SOURCE.get(source, {})
        if name not in assignments.get(actor, ()):
            raise PermissionError("tool_not_available")
        result = await _run(state, actor, name, source, payload, outcome)
        status = "ok"
        return json.dumps(result, ensure_ascii=False)
    except PermissionError as exc:
        if outcome.get("decision") == "allow":
            outcome.update(decision="deny", reason=str(exc))
        raise
    finally:
        if not outcome:
            # 授权前就失败的调用也要留下拒绝记录。
            outcome.update(
                policy.latest.get() or dict(decision="deny", reason="invalid_call")
            )
        scope_token.invocation_id.reset(invocation)
        policy.latest.reset(decision_token)
        # 参数校验可能在视图解析前就失败，审计仍绑定真实场次，不能采信自报 ID。
        active = policy.node.get()
        audit_state = active[0] if active else state
        log(
            audit_state,
            "tool" if name in REGISTRY or source == "model" else "operation",
            actor,
            name[:MAX_TOOL_NAME_LOGGED],
            status,
            start,
            source,
            outcome,
        )


async def invoke(state, actor, name, payload=None):
    """工作流调用后端操作或正式工具，沿用同一授权与审计路径。"""
    call = dict(name=name, args={}, id=uuid.uuid4().hex, type="tool_call")
    result = await dispatch(state, actor, call, "workflow", payload)
    return json.loads(result)
