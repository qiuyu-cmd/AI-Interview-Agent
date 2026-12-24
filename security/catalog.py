"""为授权与审计统一查找权限元数据，分开维护模型和业务流程的调用权限。"""

from collections import ChainMap

from security.interview.permissions import BUSINESS_ACCESS
from security.interview.permissions import BUSINESS_RULES
from security.resources import Origin
from security.resources import SCOPE_PATTERNS
from security.resources import SideEffect
from tools.registry import ACTORS
from tools.registry import ADVANCE_PHASE
from tools.registry import END_INTERVIEW
from tools.registry import PLAN_STATE
from tools.registry import RECORD_NOTE
from tools.registry import REGISTRY
from tools.registry import TOOLS

# 只有四个正式工具可以通过工作流 invoke 或模型 dispatch 调用。
WORKFLOW = {
    "planner": set(),
    "interviewer": {PLAN_STATE},
    "supervisor": {ADVANCE_PHASE, PLAN_STATE},
    "evaluator": {RECORD_NOTE},
    "reporter": set(),
    "session_service": {END_INTERVIEW},
    "guardrail_observer": set(),
    "vision_observer": set(),
}
CAPABILITIES = REGISTRY
# 任务授权和审计同时需要两类权限。业务规则不含 handler。
PERMISSIONS = ChainMap(REGISTRY, BUSINESS_RULES)
GRANTS = {
    actor: frozenset(names) | BUSINESS_ACCESS.get(actor, set()) | TOOLS.get(actor, frozenset())
    for actor, names in WORKFLOW.items()
}


def validate_catalog() -> None:
    """启动时校验权限声明，避免优化模式关闭断言后加载错误配置。"""
    if BUSINESS_ACCESS.keys() != ACTORS.keys():
        raise ValueError("后端业务身份不完整")
    if BUSINESS_RULES.keys() & REGISTRY.keys() or ACTORS.keys() != WORKFLOW.keys():
        raise ValueError("业务操作与工具重名或执行身份不完整")
    if not TOOLS.keys() <= ACTORS.keys():
        raise ValueError("模型权限包含未知身份")
    scopes = set()
    for name, spec in PERMISSIONS.items():
        if not spec.scope or spec.scope in scopes:
            raise ValueError(f"{name} 的 scope 无效或重复")
        scopes.add(spec.scope)
        if spec.resource.pattern not in SCOPE_PATTERNS:
            raise ValueError(f"{name} 的资源范围未知")
        if name in REGISTRY and spec.enabled != callable(spec.handler):
            raise ValueError(f"{name} 的启用状态与处理函数不符")
        if not isinstance(spec.side_effect, SideEffect) or not isinstance(
            spec.origin, Origin
        ):
            raise ValueError(f"{name} 缺少可信来源或副作用声明")
        if name in BUSINESS_RULES and spec.origin is Origin.NONE:
            raise ValueError(f"{name} 不能作为模型工具")
        if spec.side_effect in (SideEffect.EXTERNAL, SideEffect.HOST):
            if not callable(spec.compensate):
                raise ValueError(f"{name} 未提供补偿函数")
        if spec.enabled and spec.side_effect is not SideEffect.NONE:
            if not callable(spec.expected_update):
                raise ValueError(f"{name} 缺少写入结果核验规则")
            if spec.validate_result is not None and not callable(spec.validate_result):
                raise ValueError(f"{name} 的返回值核验规则无效")
        if spec.side_effect is SideEffect.NONE:
            if spec.scope.endswith((".write", ".export")):
                raise ValueError(f"{name} 的写权限缺少副作用声明")
        elif spec.origin is Origin.NONE:
            raise ValueError(f"{name} 不能直接向模型开放写入")
        elif (
            spec.enabled
            and spec.side_effect is not SideEffect.LOCAL
            and not spec.contract
            and not (name in REGISTRY and spec.contract == ())
        ):
            raise ValueError(f"{name} 缺少写入字段契约")
    for actor, names in GRANTS.items():
        if not WORKFLOW[actor] <= REGISTRY.keys():
            raise ValueError(f"{actor} 的工具白名单包含非工具名称")
        if not BUSINESS_ACCESS[actor] <= BUSINESS_RULES.keys():
            raise ValueError(f"{actor} 的业务权限包含未知操作")
        for name in names:
            if name not in PERMISSIONS or not PERMISSIONS[name].enabled:
                raise ValueError(f"{actor} 分配了不存在或未启用的操作 {name}")
        for name in TOOLS.get(actor, ()):
            if name not in REGISTRY or name not in WORKFLOW[actor]:
                raise ValueError(f"{actor} 不能向模型绑定 {name}")
            spec = REGISTRY[name]
            if spec.origin is not Origin.NONE and not (
                spec.origin is Origin.GUARDED and spec.side_effect is SideEffect.INTERNAL
            ):
                raise ValueError(f"{name} 不允许模型申请")
            if not spec.description:
                raise ValueError(f"{name} 缺少工具说明")


validate_catalog()
