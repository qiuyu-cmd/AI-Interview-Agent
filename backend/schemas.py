"""请求与模型输出的 Pydantic schema。所有输入禁止多余字段。"""

import unicodedata
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import field_validator

# 时间戳上限：2100-01-01，防止溢出。
MAX_TIMESTAMP = 4_102_444_800_000
MAX_NOTE_CHARS = 300  # 与评分依据和 OPA 的笔记正文上限一致。


class NoteInput(BaseModel):
    """评估工作流的笔记参数，场次、轮次和写入方式均由后端绑定。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    topic: Literal["experience", "skills", "behavioral", "quick"]
    content: str = Field(min_length=1, max_length=MAX_NOTE_CHARS)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        """拒绝空白及隐藏控制字符，避免展示文本时出现方向覆盖等歧义。"""
        if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
            raise ValueError("invalid_note_character")
        if not value.strip():
            raise ValueError("empty_note")
        return value.strip()


def note_content(evidence: str) -> str:
    """将模型返回的多行依据归一为单行，保留正文，不静默截断。"""
    return " ".join(evidence.split())


class Setup(BaseModel):
    """HR 发布面试任务时的配置。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["live", "local"] = "live"
    position: str = Field(min_length=1, max_length=60)
    experience: str = Field(max_length=30)
    difficulty: Literal["基础", "进阶", "挑战"]
    count: int = Field(ge=1, le=8)
    candidate_id: str = Field(min_length=1, max_length=64)
    use_resume: bool = True
    resume_id: str = Field(min_length=1, max_length=64)
    duration: int = Field(default=30, ge=5, le=60)
    scheduled_at: int | None = Field(default=None, ge=0, le=MAX_TIMESTAMP)
    focus: str = Field(
        default="专业基础、项目经验和解决问题的能力", min_length=1, max_length=500
    )
    rubric: str = Field(
        default="基于真实案例和可核实的结果给分", min_length=1, max_length=1000
    )
    weights: tuple[int, int, int] = (40, 30, 30)
    jd: str = Field(default="", max_length=3000)
    style: Literal["亲和", "专业", "严格"] = "专业"

    @field_validator("weights")
    @classmethod
    def valid_weights(cls, weights):
        """三个维度权重非负且合计 100。"""
        if min(weights) < 0 or sum(weights) != 100:
            raise ValueError("权重合计须为 100")
        return weights


class Submit(BaseModel):
    """候选人提交的一轮答案。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    turn: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=5000)


class Plan(BaseModel):
    """规划师输出：主问题考点列表。"""

    topics: list[str] = Field(min_length=1, max_length=8)


class Question(BaseModel):
    """面试官输出：单个面试问题。"""

    question: str = Field(min_length=5, max_length=220)


class Evaluation(BaseModel):
    """评估员输出：三维评分与依据。

    字段清单同时是 PDP 字段授权的白名单上限（见 security/fields.py）。
    """

    accuracy: int = Field(ge=0, le=100)
    clarity: int = Field(ge=0, le=100)
    depth: int = Field(ge=0, le=100)
    evidence: str = Field(min_length=1, max_length=MAX_NOTE_CHARS)
    suggestion: str = Field(min_length=1, max_length=400)
    followup: str = Field(default="", max_length=160)


class Report(BaseModel):
    """报告员输出：第三人称面试总结。"""

    summary: str = Field(min_length=1, max_length=500)
    strengths: list[str] = Field(max_length=4)
    improvements: list[str] = Field(min_length=1, max_length=4)


class Route(BaseModel):
    """主控官输出：追问还是进入下一环节。"""

    decision: Literal["followup", "next"]
