"""本地安全验证台。只在独立进程中加载合成数据和专用 OPA。"""

import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import sys
from threading import Lock
from threading import Thread
import time
from uuid import uuid4
import webbrowser

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import FileResponse
from fastapi.responses import Response

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "scripts" / "lab"
HOST = "127.0.0.1"
PORT = 8770
ADDRESS = f"{HOST}:{PORT}"
START_TIMEOUT = 12
LOCK = Lock()


def build_app(run_case):
    """仅开放固定页面与五个白名单用例，不接收用户数据和自定义策略。"""
    app = FastAPI(openapi_url=None)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.headers.get("host") != ADDRESS:
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        return response

    @app.get("/ready")
    def ready():
        return {"lab": "interview-lab"}

    @app.get("/")
    def index():
        return FileResponse(PUBLIC / "index.html")

    @app.get("/lab.css")
    def styles():
        return FileResponse(PUBLIC / "lab.css")

    @app.get("/lab.js")
    def script():
        return FileResponse(PUBLIC / "lab.js")

    @app.post("/run/{case}")
    def run(request: Request, case: str):
        if request.headers.get("origin") != f"http://{ADDRESS}":
            raise HTTPException(403)
        if case not in {"export", "stage", "fields", "token", "write"}:
            raise HTTPException(404)
        if not LOCK.acquire(blocking=False):
            raise HTTPException(409, "另一个实验正在运行，请稍后再试。")
        try:
            return run_case(case) | {"run_id": uuid4().hex[:10]}
        finally:
            LOCK.release()

    return app


def serve(directory, port, process):
    """确保数据库、密钥、检查点和模型设置与日常服务分开。"""
    url = f"http://{HOST}:{port}/health"
    end = time.monotonic() + START_TIMEOUT
    with httpx.Client(trust_env=False, timeout=1) as client:
        while time.monotonic() < end and process.poll() is None:
            try:
                if client.get(url).is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("实验 OPA 启动失败")

    db = directory / "lab.sqlite"
    os.environ.update(
        INTERVIEW_DB=str(db),
        INTERVIEW_OPA_PORT=str(port),
        AGENT_SECURITY_DEMO_LLM_API_KEY="offline",
        AGENT_SECURITY_DEMO_LLM_BASE_URL="http://127.0.0.1:1",
        SCOPE_TOKEN_SECRET=uuid4().hex,
        AGENT_TOKEN_SECRET=uuid4().hex,
    )
    # 先完成隔离配置，再加载有数据库、签名和模型初始化逻辑的模块。
    from backend import settings

    settings.LOCAL = directory
    from database import store
    from scripts.lab_cases import run_case

    if store.db_path.resolve() != db.resolve():
        raise RuntimeError("需要独立实验数据库")
    try:
        uvicorn.run(build_app(run_case), host=HOST, port=PORT, access_log=False)
    finally:
        store.engine.dispose()


def is_running():
    """识别已经启动的验证台，避免重复启动实验进程。"""
    try:
        with httpx.Client(trust_env=False, timeout=1) as client:
            response = client.get(f"http://{ADDRESS}/ready")
            return response.json().get("lab") == "interview-lab"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def open_when_ready():
    """用户双击启动器时，在本地服务就绪后打开浏览器。"""
    end = time.monotonic() + 45
    while time.monotonic() < end:
        if is_running():
            webbrowser.open(f"http://{ADDRESS}/")
            return
        time.sleep(0.5)


def main():
    """单独启动回环地址上的实验服务，结束时回收 OPA 和临时目录。"""
    if is_running():
        if "--open" in sys.argv:
            open_when_ready()
        return
    if "--open" in sys.argv:
        Thread(target=open_when_ready, daemon=True).start()
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        port = probe.getsockname()[1]
    args = [
        str(ROOT / ".runtime" / "opa.exe"),
        "run",
        "--server",
        f"--addr={HOST}:{port}",
        "--authorization=basic",
        "--log-level=error",
        str(ROOT / "security" / "opa"),
    ]
    with TemporaryDirectory() as temp, subprocess.Popen(args) as process:
        try:
            serve(Path(temp), port, process)
        finally:
            process.terminate()


if __name__ == "__main__":
    main()
