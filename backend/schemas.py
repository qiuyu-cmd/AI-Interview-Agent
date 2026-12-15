from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator


class Setup(BaseModel):
    mode: Literal["live", "local"] = "live"
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    position: str = Field(min_length=1, max_length=60)
    experience: str = Field(max_length=30)
    difficulty: Literal["基础", "进阶", "挑战"]
    count: int = Field(ge=1, le=8)
    candidate_id: str = Field(min_length=1, max_length=64)
    use_resume: bool = True
    resume_id: str = Field(min_length=1, max_length=64)
    duration: int = Field(default=30, ge=5, le=60)
    scheduled_at: int | None = Field(default=None, ge=0, le=4102444800000)
    focus: str = Field(
        default="专业基础、项目经验和解决问题的能力", min_length=1, max_length=500
    )
    rubric: str = Field(
        default="基于真实案例和可核实的结果给分", min_length=1, max_length=1000
    )
    weights: tuple[int, int, int] = (40, 30, 30)

    @field_validator("weights")
    @classmethod
    def valid_weights(cls, w):
        if min(w) < 0 or sum(w) != 100:
            raise ValueError("权重合计须为 100")
        return w

    jd: str = Field(default="", max_length=3000)
    style: Literal["亲和", "专业", "严格"] = "专业"


class Submit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    turn: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=5000)


class Plan(BaseModel):
    topics: list[str] = Field(min_length=1, max_length=8)


class Question(BaseModel):
    question: str = Field(min_length=5, max_length=220)


class Evaluation(BaseModel):
    accuracy: int = Field(ge=0, le=100)
    clarity: int = Field(ge=0, le=100)
    depth: int = Field(ge=0, le=100)
    evidence: str = Field(min_length=1, max_length=300)
    suggestion: str = Field(min_length=1, max_length=400)
    followup: str = Field(default="", max_length=160)


class Report(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    strengths: list[str] = Field(max_length=4)
    improvements: list[str] = Field(min_length=1, max_length=4)


class Route(BaseModel):
    decision: Literal["followup", "next"]
