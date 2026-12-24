"""Central resource catalog. Tools reference these kinds; this module never imports tools."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


class ResourceKind(Enum):
    """Business objects a tool may operate on."""

    CANDIDATE_PROFILE = "candidate_profile"
    RESUME = "resume"
    JOB_DESCRIPTION = "job_description"
    INTERVIEW_PLAN = "interview_plan"
    INTERVIEW_NOTE = "interview_note"
    INTERVIEW_PHASE = "interview_phase"
    INTERVIEW_SESSION = "interview_session"
    INTERVIEW_HISTORY = "interview_history"
    EVALUATION = "evaluation"
    ANSWER = "answer"
    REPORT = "report"


class SideEffect(Enum):
    """What executing a tool may change.

    none      no business write or mutation
    local     modifies local files or the workspace
    internal  modifies data of the internal system
    external  interacts with external systems, may send data or trigger external actions
    host      affects the host runtime environment
    """

    NONE = "none"
    LOCAL = "local"
    INTERNAL = "internal"
    EXTERNAL = "external"
    HOST = "host"


class Origin(Enum):
    """Who is allowed to trigger the tool."""

    NONE = "none"  # model-originated calls are allowed
    GUARDED = "guarded"  # model requests only at a designated workflow step
    INTERNAL = "internal"  # workflow-only operations
    LOCAL = "local"  # local-only entry points


# Scope patterns every resource declaration must match. "{self}" binds to the
# current session subject; "{self-task}" binds to the object frozen into the task.
SCOPE_PATTERNS = (
    "{self}",
    "{self-task}",
    "{self}/plan",
    "{self}/notes",
    "{self}/phase",
    "{self}/status",
    "{self}/answers",
    "{self}/answers/last",
    "{self}/report",
)


@dataclass(frozen=True)
class Resource:
    """What a tool touches: the object kind and the scope it is confined to."""

    kind: ResourceKind
    pattern: str

    def matches(self, concrete):
        """True when `concrete` lies inside the declared scope."""
        prefix = self.pattern.split("{", 1)[0]
        return concrete == self.pattern or concrete.startswith(prefix)


@dataclass(frozen=True)
class Capability:
    """描述操作权限和资源边界，未启用的操作没有处理函数。"""

    scope: str  #权限标识
    resource: Resource #操作的资源对象和范围
    side_effect: SideEffect  #	是否会产生副作用
    origin: Origin  #允许的调用来源类别
    handler: Callable | None #真正执行操作的函数
    description: str = "" #工具描述
    contract: tuple[str, ...] | None = None #允许写入的参数字段
    compensate: Callable | None = None  #外部副作用的补偿函数
    enabled: bool = True #是否启用
    # 写操作用独立快照推导完整预期状态，返回 None 表示不允许此次变化。
    expected_update: Callable[[dict, object], dict | None] | None = None #计算合法的状态变化
    # 只有明确声明返回值校验的写操作才能回传数据。
    validate_result: Callable[[dict, object], bool] | None = None #校验特殊操作返回值

    @property
    def resource_type(self) -> str:
        """返回发送给 PDP 的资源类型。"""
        return self.resource.kind.value
