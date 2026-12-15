"""SQLite 持久层：面试状态、候选人、简历、租约、语音绑定与审计日志。

并发控制要点：
- 轮次租约（Lease）保证同一场面试同一时刻只有一个执行者；
- 乐观锁（Interview.version）防止并发写覆盖；
- WAL 模式允许读写并发。
"""

import os
import time
import uuid

from sqlalchemy import (
    JSON,
    Column,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    event,
    select,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Session

from backend.settings import LOCAL

LEASE_TTL_SECONDS = 140  # 轮次执行租约有效期；超时视为上一轮已死
BINDING_TTL_SECONDS = 3600  # 语音房间绑定有效期
HISTORY_LIMIT = 80  # 候选人历史列表返回条数上限
TRACE_LIMIT = 250  # 单次审计查询返回条数上限


class Base(DeclarativeBase):
    pass


class Interview(Base):
    """面试会话主表；state 为完整状态快照，version 为乐观锁。"""

    __tablename__ = "interviews"
    id = Column(String, primary_key=True)
    owner = Column(String, index=True, nullable=False)
    created = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False)
    state = Column(JSON, nullable=False)


class Person(Base):
    """候选人。"""

    __tablename__ = "candidates"
    id = Column(String, primary_key=True)
    space = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)


class Resume(Base):
    """简历的历史版本；发布任务时按版本冻结绑定。"""

    __tablename__ = "resume_versions"
    id = Column(String, primary_key=True)
    space = Column(String, index=True, nullable=False)
    person = Column(String, index=True, nullable=False)
    version = Column(Integer, nullable=False)
    filename = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    created = Column(Integer, nullable=False)


class ModelAccess(Base):
    """HR 对手动禁用的模型工具的记录；无记录 = 未禁用。"""

    __tablename__ = "model_tool_access"
    workspace = Column(String, primary_key=True)
    actor = Column(String, primary_key=True)
    tool = Column(String, primary_key=True)


class Trace(Base):
    """审计日志：每次工具调用与代理节点执行都落一条，含策略决策结果。"""

    __tablename__ = "calls"
    id = Column(Integer, primary_key=True)
    interview_id = Column(String, index=True)
    kind = Column(String)
    actor = Column(String)
    operation = Column(String)
    status = Column(String)
    elapsed = Column(Integer)
    at = Column(Integer)
    turn = Column(Integer)

    trace_id = Column(String)
    task_id = Column(String)
    user_id = Column(String)
    source = Column(String)
    decision = Column(String)
    reason = Column(String)
    policy_version = Column(String)
    resource_version = Column(String)
    parent = Column(String)
    original_user = Column(String)
    allowed_fields = Column(JSON(none_as_null=True))


class Lease(Base):
    """轮次执行租约：同一会话同时只有一个持有者。"""

    __tablename__ = "turn_leases"
    sid = Column(String, primary_key=True)
    token = Column(String)
    expires = Column(Integer)


class Binding(Base):
    """语音房间与面试会话的绑定。"""

    __tablename__ = "voice_rooms"
    session_expiry = Column(Integer)
    sid = Column(String, primary_key=True)
    room = Column(String, unique=True)
    expires = Column(Integer)


db_path = LOCAL / os.getenv("INTERVIEW_DB", "interviews.sqlite")
checkpoint_path = db_path.with_suffix(".checkpoints.sqlite")
engine = create_engine(
    "sqlite:///" + str(db_path),
    connect_args={"timeout": 10},
)


@event.listens_for(engine, "connect")
def _enable_wal(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA journal_mode=WAL")


Base.metadata.create_all(engine)


def _migrate(db):
    """就地补列迁移：老库缺列时逐个 ALTER，保证幂等。"""
    call_columns = {c[1] for c in db.exec_driver_sql("PRAGMA table_info(calls)")}
    if "allowed_fields" not in call_columns:
        db.exec_driver_sql("ALTER TABLE calls ADD COLUMN allowed_fields JSON")
    room_columns = {
        c[1] for c in db.exec_driver_sql("PRAGMA table_info(voice_rooms)")
    }
    if "session_expiry" not in room_columns:
        db.exec_driver_sql("ALTER TABLE voice_rooms ADD COLUMN session_expiry INTEGER")
    added_columns = (
        "trace_id",
        "task_id",
        "user_id",
        "source",
        "decision",
        "reason",
        "policy_version",
        "resource_version",
        "parent",
        "original_user",
    )
    for name in added_columns:
        if name not in call_columns:
            db.exec_driver_sql(f"ALTER TABLE calls ADD COLUMN {name} VARCHAR")


with engine.begin() as db:
    db.exec_driver_sql("BEGIN IMMEDIATE")
    _migrate(db)


class Conflict(Exception):
    """并发冲突：租约失效、版本不匹配或语音会话过期。"""


def bind(sid, room, session_expiry=None):
    """绑定语音房间与面试会话；返回被顶替的旧房间号（无则 None）。"""
    with engine.begin() as db:
        previous = db.scalar(select(Binding.room).where(Binding.sid == sid))
        values = dict(
            sid=sid,
            room=room,
            expires=int(time.time()) + BINDING_TTL_SECONDS,
            session_expiry=session_expiry,
        )
        db.execute(
            insert(Binding)
            .values(**values)
            .on_conflict_do_update(index_elements=["sid"], set_=values)
        )
        return previous


def unbind(sid, room):
    """解除指定房间与面试会话的绑定。"""
    with engine.begin() as db:
        db.execute(delete(Binding).where(Binding.sid == sid, Binding.room == room))


def by_room(room):
    """按房间号反查面试状态；绑定过期即拒绝。"""
    with engine.connect() as db:
        result = db.scalar(
            select(Interview.state)
            .join(Binding, Binding.sid == Interview.id)
            .where(Binding.room == room, Binding.expires > time.time())
        )
        if not result:
            raise Conflict("语音会话已失效")
        return result


def claim(sid):
    """抢占轮次执行租约。上一轮租约未过期时抛 Conflict。"""
    token = uuid.uuid4().hex
    values = dict(sid=sid, token=token, expires=int(time.time()) + LEASE_TTL_SECONDS)
    with engine.begin() as db:
        result = db.execute(
            insert(Lease)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["sid"], set_=values, where=Lease.expires < time.time()
            )
        )
        if result.rowcount != 1:
            raise Conflict("上一轮仍在处理中")
    return token


def release(sid, token):
    """释放自己持有的租约；token 不匹配则无操作。"""
    with engine.begin() as db:
        db.execute(delete(Lease).where(Lease.sid == sid, Lease.token == token))


def load(sid, owner):
    """按 (id, owner) 加载面试状态；不存在返回 None。"""
    with Session(engine) as db:
        row = db.scalar(
            select(Interview).where(Interview.id == sid, Interview.owner == owner)
        )
        return row.state if row else None


def save(state, expected=None, lease=None, room=None):
    """保存面试状态。

    expected 为 None 时插入新行；否则走乐观锁更新（版本不匹配抛 Conflict）。
    带租约时先验证租约与语音绑定仍有效，防止过期执行者写回脏数据。
    """
    sid = state["id"]
    with Session(engine) as db, db.begin():
        if lease:
            db.execute(text("BEGIN IMMEDIATE"))
            held_token = db.scalar(select(Lease.token).where(Lease.sid == sid))
            if held_token != lease:
                raise Conflict("该轮执行权已失效")
            if room:
                bound_room = db.scalar(
                    select(Binding.room).where(
                        Binding.sid == sid, Binding.expires > time.time()
                    )
                )
                if bound_room != room:
                    raise Conflict("语音会话已失效")
        if expected is None:
            db.add(
                Interview(
                    id=sid,
                    owner=state["owner"],
                    created=state["created"],
                    version=0,
                    state=state,
                )
            )
        else:
            result = db.execute(
                update(Interview)
                .where(Interview.id == sid, Interview.version == expected)
                .values(state=state, version=expected + 1)
            )
            if result.rowcount != 1:
                raise Conflict("会话版本已改变")


def history(owner):
    """某 owner 的面试历史摘要，按创建时间倒序。"""
    with Session(engine) as db:
        rows = db.scalars(
            select(Interview)
            .where(Interview.owner == owner)
            .order_by(Interview.created.desc())
            .limit(HISTORY_LIMIT)
        )
        return [
            dict(
                id=r.id,
                position=r.state["setup"]["position"],
                created=r.created,
                status=r.state["status"],
                count=len(r.state["answers"]),
                score=(r.state.get("report") or {}).get("score"),
            )
            for r in rows
        ]


def log(state, kind, actor, op, status, start, source="workflow", outcome=None):
    """落一条审计记录。outcome 来自策略决策，缺省字段记为 None。"""
    outcome = outcome or {}
    with Session(engine) as db, db.begin():
        db.add(
            Trace(
                interview_id=state["id"],
                kind=kind,
                trace_id=state.get("trace_id"),
                task_id=state.get("task_id"),
                user_id=state.get("initiator", state.get("user_id")),
                source=source,
                actor=actor,
                decision=outcome.get("decision"),
                reason=outcome.get("reason"),
                policy_version=outcome.get("policy_version"),
                resource_version=outcome.get("version"),
                parent=outcome.get("parent"),
                original_user=outcome.get("original_user"),
                allowed_fields=outcome.get("allowed_fields"),
                operation=op,
                status=status,
                at=int(time.time() * 1000),
                elapsed=round((time.perf_counter() - start) * 1000),
                turn=len(state["answers"]),
            )
        )


# 审计查询返回的字段清单；与 Trace 列一一对应。
TRACE_FIELDS = (
    "id",
    "kind",
    "actor",
    "operation",
    "status",
    "at",
    "elapsed",
    "turn",
    "trace_id",
    "task_id",
    "user_id",
    "source",
    "decision",
    "reason",
    "policy_version",
    "resource_version",
    "parent",
    "original_user",
    "allowed_fields",
)


def traces(sid):
    """某场面试的审计记录，按时间倒序。"""
    with Session(engine) as db:
        return [
            {k: getattr(r, k) for k in TRACE_FIELDS}
            for r in db.scalars(
                select(Trace)
                .where(Trace.interview_id == sid)
                .order_by(Trace.id.desc())
                .limit(TRACE_LIMIT)
            )
        ]
