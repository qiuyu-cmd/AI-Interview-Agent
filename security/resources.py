"""Central resource catalog. Tools reference these kinds; this module never imports tools."""

from dataclasses import dataclass
from enum import Enum


class ResourceKind(Enum):
    """Business objects a tool may operate on."""

    CANDIDATE_PROFILE = "candidate_profile"
    RESUME = "resume"
    JOB_DESCRIPTION = "job_description"
    QUESTION_BANK = "question_bank"
    INTERVIEW_PLAN = "interview_plan"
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
    INTERNAL = "internal"  # workflow-internal writes only
    LOCAL = "local"  # local-only entry points


# Scope patterns every resource declaration must match. "{self}" binds to the
# current session subject; "{self-task}" binds to the object frozen into the task.
SCOPE_PATTERNS = (
    "{self}",
    "{self-task}",
    "{self}/plan",
    "{self}/answers",
    "{self}/answers/last",
    "{self}/report",
    "bank",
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
