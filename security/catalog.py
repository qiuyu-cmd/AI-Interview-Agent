"""为授权与审计统一查找权限元数据，分开维护模型和业务流程的调用权限。"""

from backend.operations import OPERATIONS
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

# 业务操作不参与模型绑定。工作流与面试官仅共享当前计划的只读投影。
WORKFLOW = {
    "planner": {
        "get_candidate_profile",
        "get_resume",
        "get_job_description",
        "save_interview_plan",
    },
    "interviewer": {PLAN_STATE, "get_interview_history"},
    "supervisor": {ADVANCE_PHASE, PLAN_STATE, "get_interview_history"},
    "evaluator": {RECORD_NOTE, "get_interview_history", "save_evaluation"},
    "reporter": {"get_interview_history", "get_evaluations", "generate_report"},
    "session_service": {END_INTERVIEW, "save_answer", "export_report"},
    "guardrail_observer": set(),
    "vision_observer": set(),
}
CAPABILITIES = OPERATIONS | REGISTRY
GRANTS = {
    actor: frozenset(names) | TOOLS.get(actor, frozenset())
    for actor, names in WORKFLOW.items()
}


def validate_catalog() -> None:
    """启动时校验权限声明，避免优化模式关闭断言后加载错误配置。"""
    if OPERATIONS.keys() & REGISTRY.keys() or ACTORS.keys() != WORKFLOW.keys():
        raise ValueError("业务操作与工具重名或执行身份不完整")
    if not TOOLS.keys() <= ACTORS.keys():
        raise ValueError("模型权限包含未知身份")
    scopes = set()
    for name, spec in CAPABILITIES.items():
        if not spec.scope or spec.scope in scopes:
            raise ValueError(f"{name} 的 scope 无效或重复")
        scopes.add(spec.scope)
        if spec.resource.pattern not in SCOPE_PATTERNS:
            raise ValueError(f"{name} 的资源范围未知")
        if spec.enabled != callable(spec.handler):
            raise ValueError(f"{name} 的启用状态与处理函数不符")
        if not isinstance(spec.side_effect, SideEffect) or not isinstance(
            spec.origin, Origin
        ):
            raise ValueError(f"{name} 缺少可信来源或副作用声明")
        if name in OPERATIONS and spec.origin is Origin.NONE:
            raise ValueError(f"{name} 不能作为模型工具")
        if spec.side_effect in (SideEffect.EXTERNAL, SideEffect.HOST):
            if not callable(spec.compensate):
                raise ValueError(f"{name} 未提供补偿函数")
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
        for name in names:
            if name not in CAPABILITIES or not CAPABILITIES[name].enabled:
                raise ValueError(f"{actor} 分配了不存在或未启用的操作 {name}")
        for name in TOOLS.get(actor, ()):
            if name not in REGISTRY or REGISTRY[name].origin is not Origin.NONE:
                raise ValueError(f"{actor} 不能向模型绑定 {name}")
            if not REGISTRY[name].description:
                raise ValueError(f"{name} 缺少工具说明")


validate_catalog()
