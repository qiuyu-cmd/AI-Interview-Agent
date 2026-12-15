"""The room name resolves to a single server-bound task. No client-supplied identity."""

from backend.schemas import Submit
from backend import service
from database import store


class InterviewAdapter:
    def __init__(self, room):
        self.room = room
        s = self.read()
        self.sid = s["id"]
        self.owner = s["owner"]

    def read(self):
        return store.by_room(self.room)

    async def answer(self, text, turn):
        from security import policy
        state=self.read()
        with store.engine.connect() as db:
            expiry=db.scalar(store.select(store.Binding.session_expiry).where(store.Binding.room==self.room))
        if not expiry:raise store.Conflict("请重新连接语音")
        token=policy.principal.set(dict(user=state["user_id"],owner=self.owner,workspace=state["workspace"],role="candidate",expires_at=expiry,permission="interview.take"))
        try:
            return await service.advance(self.sid,self.owner,Submit(turn=turn,answer=text),room=self.room)
        finally:policy.principal.reset(token)
