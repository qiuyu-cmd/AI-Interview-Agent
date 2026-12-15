"""LiveKit 语音调度：显式派发 agent，只有候选人 token 离开后端。"""

import asyncio
import uuid
from datetime import timedelta

from livekit import api

from database import store

from .settings import LK_KEY, LK_SECRET, LK_URL

AGENT_NAME = "echo-interviewer"

RETIRE_TIMEOUT = 3  # 退役旧房间的超时（秒）
DISPATCH_TIMEOUT = 8  # 派发新 agent 的超时（秒）
TOKEN_TTL_MINUTES = 30  # 候选人 token 有效期


async def retire(sid, room):
    """解绑并删除旧语音房间。删除失败可容忍：无人的 job 会自行过期。"""
    store.unbind(sid, room)
    try:
        async with asyncio.timeout(RETIRE_TIMEOUT), api.LiveKitAPI(
            LK_URL, LK_KEY, LK_SECRET
        ) as lk:
            await lk.room.delete_room(api.DeleteRoomRequest(room=room))
    except Exception:
        pass


async def dispatch(sid, expiry):
    """为面试会话派发语音房间与 agent，返回候选人入会凭据。

    同一会话只保留一个活跃绑定；新派发会顶替旧房间。
    失败时解绑回滚，避免留下悬空绑定。
    """
    room = "interview-" + uuid.uuid4().hex
    previous = store.bind(sid, room, expiry)
    if previous:
        await retire(sid, previous)
    try:
        async with asyncio.timeout(DISPATCH_TIMEOUT), api.LiveKitAPI(
            LK_URL, LK_KEY, LK_SECRET
        ) as lk:
            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(room=room, agent_name=AGENT_NAME)
            )
        # 只给候选人最小权限：进房、发麦克风、订阅、发数据。
        token = (
            api.AccessToken(LK_KEY, LK_SECRET)
            .with_identity("candidate")
            .with_ttl(timedelta(minutes=TOKEN_TTL_MINUTES))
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
