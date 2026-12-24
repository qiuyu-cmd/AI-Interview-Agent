"""通用执行后核验。能力声明提供预期状态计算和外部补偿函数。"""

import copy

from security.resources import SideEffect

MAX_PATH_SEGMENTS = 4  # 脏路径追踪的最大深度；更深的变化按父路径整体记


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
    if _same_data(before, after):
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


def snapshot(state):
    """保存独立状态，供业务规则重建预期结果和异常回滚使用。"""
    return copy.deepcopy(state)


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


def verify(before, after, spec, payload):
    """只读操作不得修改状态，写操作必须同时满足字段、范围和预期变化。"""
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
        if not _same_data(before, after):
            violations.add(("scope", ()))
        return violations
    expected = spec.expected_update(before, payload) if spec.expected_update else None
    if expected is None or not _same_data(expected, after):
        violations.add(("delta", segments))
    if not segments:
        return violations
    # 声明子树 = 父路径中除声明资源本身以外的部分。写工具的合法效果
    # 是"把数据写入声明资源"，因此核对时把声明资源从父路径中剔除，
    # 只比较其余兄弟键是否被改动；声明资源自身的删除/替换单独判断。
    parent_segments = segments[:-1]
    resource = segments[-1]
    parent_before = _node(before, parent_segments)
    parent_now = _node(after, parent_segments)
    if not isinstance(parent_before, dict) or not isinstance(parent_now, dict):
        # 父路径被删除或替换：声明资源连同父结构一起被破坏，越界。
        violations.add(("scope", segments))
        return violations
    siblings_before = {k: v for k, v in parent_before.items() if k != resource}
    siblings_now = {k: v for k, v in parent_now.items() if k != resource}
    for path in _dirty_paths(siblings_before, siblings_now):
        # 兄弟键被改写：handler 动了声明范围之外的东西。
        violations.add(("scope", parent_segments + path))
    if resource not in parent_now:
        # 声明资源被整体删除：越界。
        violations.add(("scope", (resource,)))
    else:
        # 声明资源被替换成不同类型：越界。唯一豁免是 None → 容器
        # （首次写入），换成其他类型（如 str）同样是越界。
        resource_before = parent_before.get(resource)
        resource_now = parent_now[resource]
        if resource_before is None:
            if not isinstance(resource_now, (dict, list)):
                violations.add(("scope", (resource,)))
        elif not isinstance(resource_before, type(resource_now)):
            violations.add(("scope", (resource,)))
    return violations


class PostExecViolation(Exception):
    """POST-EXEC 核对发现副作用越界：状态已回滚，本次调用视为失败。"""


def enforce(before, after, spec, payload, outcome):
    """核对执行结果；越界即回滚状态、触发补偿、改写决策为 deny 并抛异常。

    - 可回滚副作用（internal/local）：直接恢复执行前快照；
    - 不可回滚副作用（external/host）：先调用注册的补偿动作再回滚，
      补偿失败不阻断回滚但会记录在决策结果中（compensation_failed）。
    决策结果中的违规项收敛为可读字符串，如 "contract:role" / "scope:answers"。
    """
    violations = verify(before, after, spec, payload)
    if not violations:
        return
    compensation_failed = False
    if spec.side_effect in (SideEffect.EXTERNAL, SideEffect.HOST) and spec.compensate:
        try:
            spec.compensate(copy.deepcopy(before))
        except Exception:  # 补偿失败不掩盖越界事实，但必须留痕。
            compensation_failed = True
    rollback(after, before)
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


def rollback(state, before):
    """原地恢复整个状态，即使处理器已移除目标路径。"""
    state.clear()
    state.update(before)
