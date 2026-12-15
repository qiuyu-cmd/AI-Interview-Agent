"""房间名解析为唯一的服务器绑定任务。身份一律服务端派生，不认客户端自报。"""

from backend import service
from backend.schemas import Submit
from database import store

CANDIDATE_ROLE = "candidate"
CANDIDATE_PERMISSION = "interview.take"


class InterviewAdapter:
    """语音 worker 与授权 API 之间的桥：房间名 → 会话 → 提交答案。"""

    def __init__(self, room):
        self.room = room
        state = self.read()
        self.sid = state["id"]
        self.owner = state["owner"]

    def read(self):
        """按房间绑定读取当前面试状态；绑定失效即抛 Conflict。"""
        return store.by_room(self.room)

    async def answer(self, text, turn):
        """以候选人身份提交一轮答案。

        principal 由服务端按绑定关系构造：用户与 owner 来自会话记录，
        会话过期时间来自房间绑定表，缺一不可。
        """
        from security import policy  # 延迟导入避免循环依赖

        state = self.read()
        with store.engine.connect() as db:
            expiry = db.scalar(
                store.select(store.Binding.session_expiry).where(
                    store.Binding.room == self.room
                )
            )
        if not expiry:
            raise store.Conflict("请重新连接语音")
        token = policy.principal.set(
            dict(
                user=state["user_id"],
                owner=self.owner,
                workspace=state["workspace"],
                role=CANDIDATE_ROLE,
                expires_at=expiry,
                permission=CANDIDATE_PERMISSION,
            )
        )
        try:
            submission = Submit(turn=turn, answer=text)
            return await service.advance(
                self.sid, self.owner, submission, room=self.room
            )
        finally:
            policy.principal.reset(token)
