"""HR 操作：候选人管理、简历版本（只增不改）与面试任务发布。"""

import io
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from database.store import Person, Resume, engine
from sandbox import pdf
from sandbox.lifecycle import TaskTimeout

from . import auth
from .schemas import Setup

# 简历上传与解析的限制。
MAX_UPLOAD_BYTES = pdf.MAX_BYTES  # 上传体积上限 5 MB
MAX_DOCX_BYTES = 8 * 1024 * 1024  # docx 解压后 document.xml 上限
MAX_CONTENT_CHARS = pdf.MAX_CHARS  # 提取文本长度上限
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}

DOCX_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def hr(request: Request):
    """要求当前身份是 HR，否则 403。"""
    if request.state.role != "hr":
        raise HTTPException(403, "仅 HR 可以执行此操作")


router = APIRouter(prefix="/api/hr", dependencies=[Depends(hr)])


class PersonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=32)


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    filename: str = Field(default="粘贴文本", min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=MAX_CONTENT_CHARS)


def candidates(space):
    """该空间下的候选人 {uid: name}。"""
    return {
        uid: name
        for uid, (name, role) in auth.accounts(space).items()
        if role == "candidate"
    }


def assert_candidate(space, uid):
    """确认候选人存在，返回其名字；不存在即 404。"""
    name = candidates(space).get(uid)
    if not name:
        raise HTTPException(404, "找不到该候选人")
    return name


@router.get("/candidates")
def people(request: Request):
    """候选人列表及各自的简历版本。"""
    space = request.state.space
    result = {
        uid: dict(id=uid, name=name, versions=[])
        for uid, name in candidates(space).items()
    }
    with Session(engine) as db:
        for v in db.scalars(
            select(Resume)
            .where(Resume.space == space)
            .order_by(Resume.version.desc())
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
    """新增候选人。"""
    uid = "c_" + uuid.uuid4().hex
    with Session(engine) as db, db.begin():
        db.add(Person(id=uid, space=request.state.space, name=body.name))
    return dict(id=uid, name=body.name)


def extract(raw, suffix):
    """从上传文件中提取纯文本。加密 PDF、超大文件一律拒绝。"""
    if suffix == ".txt":
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeError:
            content = raw.decode("gb18030")
    elif suffix == ".docx":
        from defusedxml.ElementTree import fromstring  # 防 XXE

        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            item = archive.getinfo("word/document.xml")
            if item.file_size > MAX_DOCX_BYTES:
                raise ValueError("docx too large")
            root = fromstring(archive.read(item))
        content = "\n".join(
            "".join(t.text or "" for t in p.iter(DOCX_NAMESPACE + "t"))
            for p in root.iter(DOCX_NAMESPACE + "p")
        )
    elif suffix == ".pdf":
        return pdf.extract_pdf(raw)
    else:
        raise ValueError("unsupported extension")
    return content.replace("\x00", "").strip()


@router.post("/extract")
async def preview(request: Request, filename: str):
    """流式接收并解析简历上传，返回提取文本供预览。"""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, "请选择 PDF、DOCX 或 TXT 文件")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "简历不可超过 5 MB")
        data.extend(chunk)
    try:
        content = await run_in_threadpool(extract, bytes(data), ext)
    except pdf.InvalidPdf as error:
        raise HTTPException(422, str(error)) from None
    except TaskTimeout:
        raise HTTPException(504, "PDF 解析超时，请简化文件或粘贴文本。") from None
    except pdf.PdfUnavailable:
        raise HTTPException(
            503, "PDF 沙箱繁忙或不可用，请确认 Docker Desktop 已启动，稍后重试。"
        ) from None
    except Exception:
        raise HTTPException(
            422, "无法解析，请使用未加密且不超过 20 页的 PDF、DOCX 或粘贴文本。"
        ) from None
    if not content:
        raise HTTPException(422, "没有提取到文字。扫描件请先转成文本再粘贴。")
    if len(content) > MAX_CONTENT_CHARS:
        raise HTTPException(422, "简历超过 2 万字，请精简后粘贴。")
    return {"content": content}


@router.post("/candidates/{uid}/resumes")
def save_resume(uid: str, body: ResumeInput, request: Request):
    """追加一个简历版本。版本号只增不减，旧版本永久保留。"""
    space = request.state.space
    assert_candidate(space, uid)
    rid = uuid.uuid4().hex
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))  # 串行化版本号分配，防止并发重复
        current_max = db.scalar(
            select(func.max(Resume.version)).where(
                Resume.space == space, Resume.person == uid
            )
        )
        version = 1 + (current_max or 0)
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
    """按 (space, person, id) 三重定位读取简历，防止跨候选人越权。"""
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
    """发布面试任务：冻结简历版本、能力清单与任务指纹。

    发布后 setup 不可再改；grants 在此刻定型，后续 HR 改配置不影响本场。
    """
    from database import store  # 延迟导入避免循环依赖
    from security.policy import fingerprint, task_scopes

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
    state["grants"] = task_scopes(state)
    state["task_version"] = fingerprint(state)
    store.save(state)
    return dict(
        id=sid,
        task_id=state["task_id"],
        status="published",
        resume_version=resume["version"],
    )
