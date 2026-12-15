from sqlalchemy import (
    create_engine,
    select,
    update,
    Column,
    String,
    Integer,
    JSON,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy import event
from backend.settings import LOCAL
import time, os, uuid
from sqlalchemy import delete, text
from sqlalchemy.dialects.sqlite import insert


class Base(DeclarativeBase):
    pass


class Interview(Base):
    __tablename__ = "interviews"
    id = Column(String, primary_key=True)
    owner = Column(String, index=True, nullable=False)
    created = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False)
    state = Column(JSON, nullable=False)


class Person(Base):
    __tablename__ = "candidates"
    id = Column(String, primary_key=True)
    space = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)


class Resume(Base):
    __tablename__ = "resume_versions"
    id = Column(String, primary_key=True)
    space = Column(String, index=True, nullable=False)
    person = Column(String, index=True, nullable=False)
    version = Column(Integer, nullable=False)
    filename = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    created = Column(Integer, nullable=False)


class ModelAccess(Base):
    __tablename__ = "model_tool_access"
    workspace = Column(String, primary_key=True)
    actor = Column(String, primary_key=True)
    tool = Column(String, primary_key=True)


class Trace(Base):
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
    __tablename__ = "turn_leases"
    sid = Column(String, primary_key=True)
    token = Column(String)
    expires = Column(Integer)


class Binding(Base):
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
def setup(db, _):
    db.execute("PRAGMA journal_mode=WAL")


Base.metadata.create_all(engine)
with engine.begin() as db:
    db.exec_driver_sql("BEGIN IMMEDIATE")
    columns = {c[1] for c in db.exec_driver_sql("PRAGMA table_info(calls)")}
    if "allowed_fields" not in columns:
        db.exec_driver_sql("ALTER TABLE calls ADD COLUMN allowed_fields JSON")
    if "session_expiry" not in {
        c[1] for c in db.exec_driver_sql("PRAGMA table_info(voice_rooms)")
    }:
        db.exec_driver_sql("ALTER TABLE voice_rooms ADD COLUMN session_expiry INTEGER")
    for name in (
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
    ):
        if name not in columns:
            db.exec_driver_sql(f"ALTER TABLE calls ADD COLUMN {name} VARCHAR")


class Conflict(Exception):
    pass


def bind(sid, room, session_expiry=None):
    with engine.begin() as db:
        previous = db.scalar(select(Binding.room).where(Binding.sid == sid))
        values = dict(
            sid=sid,
            room=room,
            expires=int(time.time()) + 3600,
            session_expiry=session_expiry,
        )
        db.execute(
            insert(Binding)
            .values(**values)
            .on_conflict_do_update(index_elements=["sid"], set_=values)
        )
        return previous


def unbind(sid, room):
    with engine.begin() as db:
        db.execute(delete(Binding).where(Binding.sid == sid, Binding.room == room))


def by_room(room):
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
    token = uuid.uuid4().hex
    values = dict(sid=sid, token=token, expires=int(time.time()) + 140)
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
    with engine.begin() as db:
        db.execute(delete(Lease).where(Lease.sid == sid, Lease.token == token))


def load(sid, owner):
    with Session(engine) as db:
        row = db.scalar(
            select(Interview).where(Interview.id == sid, Interview.owner == owner)
        )
        if not row:
            return None
        return row.state


def save(state, expected=None, lease=None, room=None):
    sid = state["id"]
    with Session(engine) as db, db.begin():
        if lease:
            db.execute(text("BEGIN IMMEDIATE"))
            if db.scalar(select(Lease.token).where(Lease.sid == sid)) != lease:
                raise Conflict("该轮执行权已失效")
            if (
                room
                and db.scalar(
                    select(Binding.room).where(
                        Binding.sid == sid, Binding.expires > time.time()
                    )
                )
                != room
            ):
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
    with Session(engine) as db:
        rows = db.scalars(
            select(Interview)
            .where(Interview.owner == owner)
            .order_by(Interview.created.desc())
            .limit(80)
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


def traces(sid):
    with Session(engine) as db:
        return [
            {
                k: getattr(r, k)
                for k in (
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
            }
            for r in db.scalars(
                select(Trace)
                .where(Trace.interview_id == sid)
                .order_by(Trace.id.desc())
                .limit(250)
            )
        ]
