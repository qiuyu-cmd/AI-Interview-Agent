"""离线验证任务边界，不依赖 Docker、SDK 或模型服务。"""

import asyncio
import unittest
from unittest.mock import AsyncMock
from unittest.mock import Mock

from sandbox.lifecycle import run_task
from sandbox.lifecycle import TaskTimeout

SHORT_SECONDS = 0.02  # 任务阻塞在事件上，测试无需真的等待数秒。


class LifecycleTest(unittest.IsolatedAsyncioTestCase):
    """覆盖创建、执行和回收各阶段的退出条件。"""

    def setUp(self):
        """用异步替身记录每次销毁。"""
        self.box = Mock(destroy=AsyncMock(return_value=None))
        self.create = AsyncMock(return_value=self.box)
        self.execute = AsyncMock(return_value="ok")

    async def test_success(self):
        """返回任务结果，恰好销毁一次。"""
        self.assertEqual(await run_task(self.create, self.execute), "ok")
        self.execute.assert_awaited_once_with(self.box)
        self.box.destroy.assert_awaited_once_with()

    async def test_invalid_timeout(self):
        """无效时限不得创建实例。"""
        for value in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                await run_task(self.create, self.execute, timeout_seconds=value)
        self.create.assert_not_called()

    async def test_create_error(self):
        """创建失败不启动任务。"""
        self.create.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            await run_task(self.create, self.execute)
        self.execute.assert_not_called()

    async def test_task_error(self):
        """保留原始错误，同时回收。"""
        self.execute.side_effect = ValueError("任务失败")
        with self.assertRaisesRegex(ValueError, "任务失败"):
            await run_task(self.create, self.execute)
        self.box.destroy.assert_awaited_once_with()

    async def test_timeout(self):
        """任务超时仍销毁。"""

        async def wait_for_event(box):
            await asyncio.Event().wait()

        with self.assertRaises(TaskTimeout):
            await run_task(self.create, wait_for_event, timeout_seconds=SHORT_SECONDS)
        self.box.destroy.assert_awaited_once_with()

    async def test_cleanup_timeout(self):
        """回收超时不能变成任务超时或成功。"""
        self.box.destroy.side_effect = TimeoutError("回收超时")
        with self.assertRaises(TimeoutError) as caught:
            await run_task(self.create, self.execute)
        self.assertIs(type(caught.exception), TimeoutError)

    async def test_cancel_during_creation(self):
        """取消与创建竞争时，取得实例后直接销毁。"""
        started = asyncio.Event()
        ready = asyncio.Event()

        async def create_later():
            started.set()
            await ready.wait()
            return self.box

        job = asyncio.create_task(run_task(create_later, self.execute))
        await started.wait()
        job.cancel()
        ready.set()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.execute.assert_not_called()
        self.box.destroy.assert_awaited_once_with()

    async def test_cancel_during_execution(self):
        """调用者取消后不能留下运行中的实例。"""
        started = asyncio.Event()

        async def wait_for_cancel(box):
            started.set()
            await asyncio.Event().wait()

        job = asyncio.create_task(run_task(self.create, wait_for_cancel))
        await started.wait()
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.box.destroy.assert_awaited_once_with()

    async def test_cancel_during_cleanup(self):
        """回收已开始时，等待销毁结束再传播取消。"""
        started = asyncio.Event()
        ready = asyncio.Event()
        done = asyncio.Event()

        async def destroy_later():
            started.set()
            await ready.wait()
            done.set()

        self.box.destroy.side_effect = destroy_later
        job = asyncio.create_task(run_task(self.create, self.execute))
        await started.wait()
        job.cancel()
        ready.set()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertTrue(done.is_set())
