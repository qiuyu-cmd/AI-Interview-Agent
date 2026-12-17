"""图状态结构：一轮工作流在节点间传递的数据。"""

from typing import TypedDict


class Flow(TypedDict):
    interview: dict  # 面试状态快照
    event: str  # start / answer / end
    text: str  # 本轮文本（答案或空）
    submitted_at: int  # 服务端接收本轮请求的毫秒时间戳
    route: str  # 督导的路由决策（reporter / interviewer）
