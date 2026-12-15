"""Windows 上的单个 AgentServer。LiveKit 按房间派发独立 job。"""

import asyncio
import logging

from livekit.agents import AgentServer, JobContext, JobRequest

from backend.rooms import AGENT_NAME
from backend.settings import LK_KEY, LK_SECRET, LK_URL

from .stt import load_model
from .worker import Worker

SERVER_PORT = 8766
INITIALIZE_TIMEOUT = 45  # 进程初始化超时（秒）
JOBS_PER_PROCESS = 4  # 单进程承载的 job 数，用于负载计算


async def accept(req: JobRequest):
    """接受 job 派发。"""
    await req.accept(identity="interviewer", name="回声面试官")


async def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    load_model()  # 启动时预热识别模型，避免首房延迟
    server = AgentServer(
        ws_url=LK_URL,
        api_key=LK_KEY,
        api_secret=LK_SECRET,
        host="127.0.0.1",
        port=SERVER_PORT,
        num_idle_processes=1,
        initialize_process_timeout=INITIALIZE_TIMEOUT,
        load_threshold=1.0,
        load_fnc=lambda s: len(s.active_jobs) / JOBS_PER_PROCESS,
    )

    @server.rtc_session(agent_name=AGENT_NAME, on_request=accept)
    async def start(ctx: JobContext):
        await Worker(ctx).run()

    await server.run()


if __name__ == "__main__":
    asyncio.run(main())
