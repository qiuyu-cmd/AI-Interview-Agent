"""为一次受信任的任务创建临时实例，结束后回收。"""

import asyncio
from collections.abc import Awaitable
from collections.abc import Callable
from collections.abc import Coroutine
import math
from typing import Any
from typing import Protocol
from typing import TypeVar


class TaskTimeout(TimeoutError):
    """任务本身超过预算，区别于 SDK 或回收阶段超时。"""


class Disposable(Protocol):
    """声明任务管理器所需的最小实例接口。"""

    async def destroy(self) -> None:
        """销毁远端实例并关闭客户端。"""
        ...


Box = TypeVar("Box", bound=Disposable)
Result = TypeVar("Result")
DEFAULT_TASK_SECONDS = 10.0  # 限制任务运行时间，创建与销毁不占用此预算。


async def run_task(
    create: Callable[[], Coroutine[Any, Any, Box]],
    task: Callable[[Box], Awaitable[Result]],
    *,
    timeout_seconds: float = DEFAULT_TASK_SECONDS,
) -> Result:
    """运行一个受信任的异步回调，销毁完成后才向调用者返回结果。"""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("任务时限必须是有限的正数")

    # 创建期间收到取消时也要取得实例句柄，否则远端可能已创建且无人回收。
    pending = asyncio.create_task(create())
    try:
        box = await asyncio.shield(pending)
    except asyncio.CancelledError:
        if not pending.cancelled():
            box = await pending
            await box.destroy()
        raise

    budget = asyncio.timeout(timeout_seconds)
    try:
        async with budget:
            return await task(box)
    except TimeoutError as error:
        if budget.expired():
            raise TaskTimeout("任务超过执行时限") from error
        raise
    finally:
        # SDK 的 close 只关闭连接。销毁失败必须向上抛出，避免误报已回收。
        cleanup = asyncio.create_task(box.destroy())
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await cleanup
            raise
