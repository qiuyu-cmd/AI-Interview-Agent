"""按需管理本机临时 OpenSandbox 服务。"""

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import time

from .runtime import HOST
from .runtime import POLL_SECONDS

START_SECONDS = 45  # 本机 Docker 和服务的冷启动预算。
STOP_SECONDS = 10  # 等待本次服务退出。
PROBE_SECONDS = 0.4  # 本机端口探测时限。
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _is_listening(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=PROBE_SECONDS):
            return True
    except OSError:
        return False


def _stop(server: subprocess.Popen) -> None:
    if server.poll() is None:
        if os.name == "nt":
            # Windows venv 启动器会再派生解释器，仅终止本次创建的进程树。
            subprocess.run(
                ["taskkill", "/PID", str(server.pid), "/T", "/F"],
                capture_output=True,
                creationflags=NO_WINDOW,
                timeout=STOP_SECONDS,
                check=True,
            )
        else:
            server.terminate()
    server.wait(timeout=STOP_SECONDS)


@contextmanager
def local_server(
    config: Path, port: int, *, required_image: str | None = None
) -> Iterator[None]:
    """独占实验端口，避免连接或停止用户已启动的其他服务。"""
    if _is_listening(port):
        raise RuntimeError(f"端口 {port} 已占用，请先结束其他沙箱实验。")
    engine = subprocess.run(
        ["docker", "info", "--format", "{{.OSType}}"],
        capture_output=True,
        timeout=START_SECONDS,
        creationflags=NO_WINDOW,
    )
    if engine.returncode or engine.stdout.strip() != b"linux":
        raise RuntimeError("请先启动 Docker Desktop 的 Linux 引擎。")

    if required_image:
        # 专用解析镜像必须在本机构建，缺失时拒绝任务，避免按短标签远程拉取。
        image = subprocess.run(
            ["docker", "image", "inspect", required_image, "--format", "{{.Id}}"],
            capture_output=True,
            timeout=START_SECONDS,
            creationflags=NO_WINDOW,
        )
        if image.returncode or not image.stdout.startswith(b"sha256:"):
            raise RuntimeError("缺少本地 PDF 解析镜像")
    log = config.with_name("sandbox-verify.log")
    python = config.parent / "venv" / "Scripts" / "python.exe"
    command = [str(python), "-m", "opensandbox_server.cli", "--config", str(config)]
    # 控制面只需要本机系统与 Docker 配置，避免继承面试后端的业务密钥。
    keys = {
        "SYSTEMROOT",
        "PATH",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "COMSPEC",
        "PATHEXT",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keys}
    env.update(PYTHONUTF8="1", NO_PROXY="localhost,127.0.0.1")
    with log.open("w", encoding="utf-8") as stream:
        server = subprocess.Popen(
            command,
            cwd=config.parent.parent,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW,
        )
        try:
            deadline = time.monotonic() + START_SECONDS
            while not _is_listening(port):
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"服务未就绪，请查看 {log}")
                time.sleep(POLL_SECONDS)
            yield
        finally:
            _stop(server)
            deadline = time.monotonic() + STOP_SECONDS
            while _is_listening(port):
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"服务退出后端口 {port} 仍被占用")
                time.sleep(POLL_SECONDS)
