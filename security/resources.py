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

    scope: str
    resource: Resource
    side_effect: SideEffect
    origin: Origin
    handler: Callable | None
    description: str = ""
    contract: tuple[str, ...] | None = None
    compensate: Callable | None = None
    enabled: bool = True

    @property
    def resource_type(self) -> str:
        """返回发送给 PDP 的资源类型。"""
        return self.resource.kind.value
