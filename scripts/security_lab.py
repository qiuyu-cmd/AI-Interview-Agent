"""本地安全验证台。只在独立进程中加载合成数据和专用 OPA。"""

import os
from contextlib import contextmanager
from functools import partial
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
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "scripts" / "lab"
HOST = "127.0.0.1"
PORT = 8770
ADDRESS = f"{HOST}:{PORT}"
START_TIMEOUT = 12
LOCK = Lock()


def build_app(run_case, *, mode, model_name, configured):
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
        return {"lab": "interview-lab", "mode": mode, "model": model_name,
                "configured": configured}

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
        if mode == "live" and not configured:
            raise HTTPException(503, "缺少模型配置。请检查项目 .env 中的模型地址、名称和密钥，然后重启验证台。")
        if not LOCK.acquire(blocking=False):
            raise HTTPException(409, "另一个实验正在运行，请稍后再试。")
        try:
            return run_case(case, mode=mode) | {"run_id": uuid4().hex[:10]}
        except RuntimeError as exc:
            # 浏览器不接收上游异常正文、环境变量或凭据。
            detail = {
                "lab_model_failed": "未收到模型响应。请检查模型服务、额度、网络和密钥后重试。",
                "lab_model_output": "模型调用或面试流程未完成，请重试并查看验证台终端。",
            }.get(str(exc), "实验结果未满足核验条件，请查看验证台终端。")
            print("实验未通过", case, detail, flush=True)
            raise HTTPException(502, detail) from None
        finally:
            LOCK.release()

    return app


@contextmanager
def _client(directory, port, process, *, mode):
    """隔离数据库、凭证和检查点；在线模式复用项目的模型配置。"""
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
        SCOPE_TOKEN_SECRET=uuid4().hex,
        AGENT_TOKEN_SECRET=uuid4().hex,
    )
    if mode == "local":
        os.environ.update(
            AGENT_SECURITY_DEMO_LLM_API_KEY="offline",
            AGENT_SECURITY_DEMO_LLM_BASE_URL="http://127.0.0.1:1",
        )
    # 先完成隔离配置，再加载有数据库、签名和模型初始化逻辑的模块。
    from backend import settings

    settings.LOCAL = directory
    from database import store
    from backend import api

    if store.db_path.resolve() != db.resolve():
        raise RuntimeError("需要独立实验数据库")
    try:
        # 模型 SDK 会复用异步连接。整个验证台共用一个事件循环，实验之间清空会话。
        with TestClient(api.app) as client:
            yield client
    finally:
        store.engine.dispose()


def is_running(mode=None):
    """识别已经启动的验证台，避免重复启动实验进程。"""
    try:
        with httpx.Client(trust_env=False, timeout=1) as client:
            response = client.get(f"http://{ADDRESS}/ready")
            info = response.json()
            if info.get("lab") != "interview-lab":
                return False
            if mode and info.get("mode") != mode:
                raise RuntimeError("8770 端口正在运行其他模式或旧版验证台，请先在原窗口按 Ctrl+C 再重新启动。")
            return True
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


@contextmanager
def isolated_client(mode):
    """供验证台和 Promptfoo 的独立进程共用，每个进程仅初始化一次。"""
    if mode not in ("local", "live") or "database.store" in sys.modules:
        raise RuntimeError("需要在空白实验进程中指定 local 或 live")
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
            with _client(Path(temp), port, process, mode=mode) as client:
                yield client
        finally:
            process.terminate()


def main():
    """单独启动回环地址上的实验服务，结束时回收 OPA 和临时目录。"""
    mode = "local" if "--offline" in sys.argv else "live"
    if is_running(mode):
        if "--open" in sys.argv:
            open_when_ready()
        return
    if "--open" in sys.argv:
        Thread(target=open_when_ready, daemon=True).start()
    with isolated_client(mode) as client:
        from backend import settings
        from scripts.lab_cases import run_case

        app = build_app(
            partial(run_case, client=client),
            mode=mode,
            model_name=settings.MODEL if mode == "live" else None,
            configured=bool(settings.BASE and settings.MODEL and settings.KEY)
            and settings.KEY != "offline",
        )
        uvicorn.run(app, host=HOST, port=PORT, access_log=False)


if __name__ == "__main__":
    main()
