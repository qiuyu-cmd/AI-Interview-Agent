"""HR operations. Resume versions are append-only. No client-selected user scopes."""

import io, time, uuid, zipfile
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text, func, select
from sqlalchemy.orm import Session
from database.store import engine, Person, Resume
from . import auth
from .schemas import Setup


def hr(request: Request):
    if request.state.role != "hr":
        raise HTTPException(403, "仅 HR 可以执行此操作")


router = APIRouter(prefix="/api/hr", dependencies=[Depends(hr)])


class PersonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=32)


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    filename: str = Field(default="粘贴文本", min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=20000)


def candidates(space):
    return {u: n for u, (n, r) in auth.accounts(space).items() if r == "candidate"}


def assert_candidate(space, uid):
    name = candidates(space).get(uid)
    if not name:
        raise HTTPException(404, "找不到该候选人")
    return name


@router.get("/candidates")
def people(request: Request):
    space = request.state.space
    result = {u: dict(id=u, name=n, versions=[]) for u, n in candidates(space).items()}
    with Session(engine) as db:
        for v in db.scalars(
            select(Resume).where(Resume.space == space).order_by(Resume.version.desc())
        ):
            if v.person in result:
                result[v.person]["versions"].append(
                    dict(
                        id=v.id,
                        version=v.version,
                        filename=v.filename,
                        created=v.created,
                    )
                )
    return list(result.values())


@router.post("/candidates")
def add(request: Request, body: PersonInput):
    uid = "c_" + uuid.uuid4().hex
    with Session(engine) as db, db.begin():
        db.add(Person(id=uid, space=request.state.space, name=body.name))
    return dict(id=uid, name=body.name)


def extract(raw, suffix):
    if suffix == ".txt":
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeError:
            content = raw.decode("gb18030")
    elif suffix == ".docx":
        from defusedxml.ElementTree import fromstring

        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            item = z.getinfo("word/document.xml")
            if item.file_size > 8 * 1024 * 1024:
                raise ValueError()
            root = fromstring(z.read(item))
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        content = "\n".join(
            "".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p")
        )
    else:
        from pypdf import PdfReader

        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted or len(pdf.pages) > 20:
            raise ValueError()
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
    return content.replace("\x00", "").strip()


@router.post("/extract")
async def preview(request: Request, filename: str):
    ext = Path(filename).suffix.lower()
    if ext not in {".pdf", ".docx", ".txt"}:
        raise HTTPException(415, "请选择 PDF、DOCX 或 TXT 文件")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 5 * 1024 * 1024:
            raise HTTPException(413, "简历不可超过 5 MB")
        data.extend(chunk)
    try:
        content = await run_in_threadpool(extract, bytes(data), ext)
    except Exception:
        raise HTTPException(
            422, "无法解析，请使用未加密且不超过 20 页的 PDF、DOCX 或粘贴文本。"
        ) from None
    if not content:
        raise HTTPException(422, "没有提取到文字。扫描件请先转成文本再粘贴。")
    if len(content) > 20000:
        raise HTTPException(422, "简历超过 2 万字，请精简后粘贴。")
    return {"content": content}


@router.post("/candidates/{uid}/resumes")
def save_resume(uid: str, body: ResumeInput, request: Request):
    space = request.state.space
    assert_candidate(space, uid)
    rid = uuid.uuid4().hex
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        version = 1 + (
            db.scalar(
                select(func.max(Resume.version)).where(
                    Resume.space == space, Resume.person == uid
                )
            )
            or 0
        )
        db.add(
            Resume(
                id=rid,
                space=space,
                person=uid,
                version=version,
                filename=body.filename,
                content=body.content,
                created=int(time.time() * 1000),
            )
        )
    return dict(id=rid, version=version)


@router.get("/candidates/{uid}/resumes/{rid}")
def read_resume(uid: str, rid: str, request: Request):
    with Session(engine) as db:
        v = db.scalar(
            select(Resume).where(
                Resume.space == request.state.space,
                Resume.person == uid,
                Resume.id == rid,
            )
        )
        if not v:
            raise HTTPException(404, "简历与候选人不匹配")
        return dict(id=v.id, version=v.version, filename=v.filename, content=v.content)


def publish(body: Setup, request: Request):
    from database import store

    space = request.state.space
    uid = body.candidate_id
    name = assert_candidate(space, uid)
    resume = read_resume(uid, body.resume_id, request)
    now = int(time.time() * 1000)
    sid = uuid.uuid4().hex
    config = body.model_dump(mode="json") | {
        "resume": resume["content"] if body.use_resume else ""
    }
    state = dict(
        id=sid,
        task_id=uuid.uuid4().hex,
        session_id=sid,
        owner=auth.owner_for(space, uid),
        workspace=auth.workspace_for(space),
        created_by=request.state.user,
        user_id=uid,
        candidate_name=name,
        resume_version=resume["version"],
        resume_filename=resume["filename"],
        created=now,
        setup=config,
        index=0,
        followup=False,
        answers=[],
        status="published",
        report=None,
    )
    from security.policy import task_scopes, fingerprint

    state["grants"] = task_scopes(state)
    state["task_version"] = fingerprint(state)
    store.save(state)
    return dict(
        id=sid,
        task_id=state["task_id"],
        status="published",
        resume_version=resume["version"],
    )
