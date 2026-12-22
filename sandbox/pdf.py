"""HR 上传接口的 PDF 隔离解析入口，供后端线程池调用。"""

import asyncio
import base64
from collections.abc import Iterator
from contextlib import contextmanager
from contextlib import ExitStack
from datetime import timedelta
import logging
import os
from pathlib import Path
import threading

from opensandbox import Sandbox
from opensandbox.models import WriteEntry
from opensandbox.models.execd import RunCommandOpts

from .lifecycle import run_task
from .lifecycle import TaskTimeout
from .local_server import local_server
from .runtime import LocalRuntime
from .runtime import PDF_IMAGE

LOGGER = logging.getLogger(__name__)
DEFAULT_HOME = Path.home() / "Documents/Codex/2026-12-21/new-chat/work"
INPUT_PATH = "/tmp/resume.pdf"
PARSER_UID = 65534  # 容器内 nobody，命令与路径均由后端固定。
COMMAND = (
    "/usr/bin/env",
    "-i",
    "/usr/local/bin/python",
    "-I",
    "-B",
    "/opt/pdf/parse.py",
)
PARSE_SECONDS = 10  # 文件传入及解析预算，创建和回收另计。
MAX_CHARS = 20_000
MAX_BYTES = 5 * 1024 * 1024
MAX_ENCODED = 4 * ((MAX_CHARS * 4 + 2) // 3)  # UTF-8 最长 4 字节再编码。
MAX_JOBS = 2  # 限制本机同时在运行的解析容器数。
SLOTS = threading.BoundedSemaphore(MAX_JOBS)


class InvalidPdf(Exception):
    """输入文件不能解析或超过简历限制。"""


class PdfUnavailable(Exception):
    """隔离环境不可用或返回了无效结果。"""


class _SharedServer:
    """并发请求只共用本机控制服务，容器、文件与 SDK 连接均独立。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._stack = ExitStack()
        self._users = 0

    @contextmanager
    def borrow(self, config: Path, port: int) -> Iterator[None]:
        """首次进入时启动服务，最后一个任务回收后关闭。"""
        with self._lock:
            if not self._users:
                self._stack.enter_context(
                    local_server(config, port, required_image=PDF_IMAGE)
                )
            self._users += 1
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                if self._users == 0:
                    self._stack.close()


_SERVER = _SharedServer()


def _decode(encoded: str) -> str:
    # 拒绝截断的日志，不能把半份简历静默交给下游。
    if not encoded.endswith(".END"):
        raise PdfUnavailable
    encoded = encoded[:-4]
    if len(encoded) > MAX_ENCODED:
        raise PdfUnavailable
    try:
        content = base64.b64decode(encoded, validate=True).decode("utf-8")
    except ValueError:
        raise PdfUnavailable from None
    if len(content) > MAX_CHARS or "\x00" in content:
        raise PdfUnavailable
    return content.strip()


async def _parse(box: Sandbox, raw: bytes) -> str:
    LOGGER.info("PDF sandbox started id=%s", box.id)
    # SDK 将整数按八进制数字解释，400 在容器内对应 0o400。
    await box.files.write_files(
        [WriteEntry(path=INPUT_PATH, data=raw, mode=400, owner="nobody")]
    )
    result = await box.commands.run(
        list(COMMAND),
        opts=RunCommandOpts(
            uid=PARSER_UID,
            gid=PARSER_UID,
            working_directory="/tmp",
            timeout=timedelta(seconds=PARSE_SECONDS),
        ),
    )
    if result.exit_code == 22:
        raise InvalidPdf("无法解析，请使用未加密且不超过 20 页的 PDF。")
    if result.exit_code == 23:
        raise InvalidPdf("简历超过 2 万字，请精简后粘贴。")
    if result.exit_code == 24:
        raise InvalidPdf("PDF 解析超出资源限制，请简化文件或粘贴文本。")
    if result.error or result.exit_code != 0:
        LOGGER.warning("PDF sandbox rejected id=%s exit=%s", box.id, result.exit_code)
        raise PdfUnavailable
    return _decode("".join(row.text.strip() for row in result.logs.stdout))


def extract_pdf(raw: bytes) -> str:
    """只在隔离环境内提取文字，服务异常时禁止降级为宿主解析。"""
    if len(raw) > MAX_BYTES or not raw.startswith(b"%PDF-"):
        raise InvalidPdf("请选择有效的 PDF 文件。")
    if not SLOTS.acquire(blocking=False):
        raise PdfUnavailable
    try:
        config = Path(os.getenv("INTERVIEW_SANDBOX_HOME", DEFAULT_HOME)) / "local.toml"
        runtime = LocalRuntime(config)
        with _SERVER.borrow(config, runtime.port):
            return asyncio.run(
                run_task(
                    runtime.create_pdf,
                    lambda box: _parse(box, raw),
                    timeout_seconds=PARSE_SECONDS,
                )
            )
    except (TaskTimeout, InvalidPdf, PdfUnavailable):
        raise
    except Exception as error:
        # SDK 异常可能包含请求内容，日志只记录异常类型。
        LOGGER.warning("PDF sandbox unavailable error=%s", type(error).__name__)
        raise PdfUnavailable from None
    finally:
        SLOTS.release()
