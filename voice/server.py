"""One Windows AgentServer. LiveKit dispatches a separate job per room."""

import asyncio, logging
from livekit.agents import AgentServer, JobContext, JobRequest
from backend.rooms import AGENT_NAME
from backend.settings import LK_KEY, LK_SECRET, LK_URL
from .worker import Worker
from .stt import load_model


async def accept(req: JobRequest):
    await req.accept(identity="interviewer", name="回声面试官")


async def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    load_model()
    server = AgentServer(
        ws_url=LK_URL,
        api_key=LK_KEY,
        api_secret=LK_SECRET,
        host="127.0.0.1",
        port=8766,
        num_idle_processes=1,
        initialize_process_timeout=45,
        load_threshold=1.0,
        load_fnc=lambda s: len(s.active_jobs) / 4,
    )

    @server.rtc_session(agent_name=AGENT_NAME, on_request=accept)
    async def start(ctx: JobContext):
        await Worker(ctx).run()

    await server.run()


if __name__ == "__main__":
    asyncio.run(main())
