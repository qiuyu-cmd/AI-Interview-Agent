"""Explicit LiveKit dispatch. Only the candidate token leaves the backend."""

import asyncio, uuid
from datetime import timedelta
from livekit import api
from .settings import LK_URL, LK_SECRET, LK_KEY
from database import store

AGENT_NAME = "echo-interviewer"


async def retire(sid, room):
    store.unbind(sid, room)
    try:
        async with asyncio.timeout(3), api.LiveKitAPI(LK_URL, LK_KEY, LK_SECRET) as lk:
            await lk.room.delete_room(api.DeleteRoomRequest(room=room))
    except Exception:
        # A job without a participant also expires on its own.
        pass


async def dispatch(sid, expiry):
    room = "interview-" + uuid.uuid4().hex
    previous = store.bind(sid, room, expiry)
    if previous:
        await retire(sid, previous)
    try:
        async with asyncio.timeout(8), api.LiveKitAPI(LK_URL, LK_KEY, LK_SECRET) as lk:
            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(room=room, agent_name=AGENT_NAME)
            )
        token = (
            api.AccessToken(LK_KEY, LK_SECRET)
            .with_identity("candidate")
            .with_ttl(timedelta(minutes=30))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room,
                    can_publish=True,
                    can_publish_sources=["microphone"],
                    can_subscribe=True,
                    can_publish_data=True,
                )
            )
            .to_jwt()
        )
        return dict(url=LK_URL, token=token)
    except Exception:
        store.unbind(sid, room)
        raise
