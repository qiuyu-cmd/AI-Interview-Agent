"""后端函数的访问范围和数据约束。规则中不保存可执行的业务函数。"""

from collections.abc import Callable
from dataclasses import dataclass

from backend.schemas import Evaluation
from security.interview import validators
from security.resources import Origin
from security.resources import Resource
from security.resources import ResourceKind
from security.resources import SideEffect


@dataclass(frozen=True)
class BusinessRule:
    """后端数据权限，供授权、读取投影与执行后核验使用。"""

    scope: str
    resource: Resource
    side_effect: SideEffect
    origin: Origin
    contract: tuple[str, ...] | None = None
    expected_update: Callable[[dict, object], dict | None] | None = None
    validate_result: Callable[[dict, object], bool] | None = None
    enabled: bool = True
    compensate: Callable | None = None

    @property
    def resource_type(self) -> str:
        return self.resource.kind.value


BUSINESS_ACCESS = {
    "planner": {
        "get_candidate_profile",
        "get_resume",
        "get_job_description",
        "save_interview_plan",
    },
    "interviewer": {"get_interview_history"},
    "supervisor": {"get_interview_history"},
    "evaluator": {"get_interview_history", "save_evaluation"},
    "reporter": {"get_interview_history", "get_evaluations", "generate_report"},
    "session_service": {"save_answer", "export_report"},
    "guardrail_observer": set(),
    "vision_observer": set(),
}

BUSINESS_RULES = {
    "get_candidate_profile": BusinessRule(
        scope="profile.read",
        resource=Resource(ResourceKind.CANDIDATE_PROFILE, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
    ),
    "get_resume": BusinessRule(
        scope="resume.read",
        resource=Resource(ResourceKind.RESUME, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
    ),
    "get_job_description": BusinessRule(
        scope="job.read",
        resource=Resource(ResourceKind.JOB_DESCRIPTION, "{self-task}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
    ),
    "get_interview_history": BusinessRule(
        scope="interview.read",
        resource=Resource(ResourceKind.INTERVIEW_HISTORY, "{self}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
    ),
    "get_evaluations": BusinessRule(
        scope="evaluation.read",
        resource=Resource(ResourceKind.EVALUATION, "{self}"),
        side_effect=SideEffect.NONE,
        origin=Origin.INTERNAL,
    ),
    "save_interview_plan": BusinessRule(
        scope="plan.write",
        resource=Resource(ResourceKind.INTERVIEW_PLAN, "{self}/plan"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        expected_update=validators.save_plan,
        contract=("topics",),
    ),
    "save_answer": BusinessRule(
        scope="answer.write",
        resource=Resource(ResourceKind.ANSWER, "{self}/answers"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        expected_update=validators.append_answer,
        contract=("index", "followup", "question", "answer"),
    ),
    "save_evaluation": BusinessRule(
        scope="evaluation.write",
        resource=Resource(ResourceKind.EVALUATION, "{self}/answers/last"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        expected_update=validators.add_evaluation,
        contract=tuple(Evaluation.model_fields),
    ),
    "generate_report": BusinessRule(
        scope="report.write",
        resource=Resource(ResourceKind.REPORT, "{self}/report"),
        side_effect=SideEffect.INTERNAL,
        origin=Origin.INTERNAL,
        expected_update=validators.save_report,
        contract=("summary", "strengths", "improvements", "score", "dimensions"),
    ),
    "export_report": BusinessRule(
        scope="report.export",
        resource=Resource(ResourceKind.REPORT, "{self}/report"),
        side_effect=SideEffect.LOCAL,
        origin=Origin.LOCAL,
        expected_update=validators.unchanged,
        validate_result=validators.valid_export,
    ),
}
