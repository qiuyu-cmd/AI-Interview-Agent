"""连接本机实验环境，为每次任务创建独立的 OpenSandbox 实例。"""

import asyncio
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
import tomllib

from opensandbox import Sandbox
from opensandbox import SandboxManager
from opensandbox.config import ConnectionConfig
from opensandbox.exceptions.sandbox import SandboxApiException

HOST = "127.0.0.1"
PDF_IMAGE = "interview-pdf:1"
IMAGE = "alpine"  # 沿用本机已缓存的实验镜像。
INSTANCE_TTL = timedelta(minutes=3)  # 服务端兜底过期时间，依赖服务正常运行。
DELETE_WAIT_SECONDS = 10  # 等待服务端完成异步删除。
POLL_SECONDS = 0.25  # 避免频繁查询本地服务。


class LocalRuntime:
    """只连接本机服务，凭证仅用于 SDK 到服务端的请求。"""

    def __init__(self, config_path: Path) -> None:
        """从项目外的本机配置加载连接参数。"""
        server = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))["server"]
        self.port = server["port"]
        if server["host"] != HOST or not 0 < self.port <= 65535:
            raise ValueError("仅支持本机回环地址和有效端口")
        if not server["api_key"].strip():
            raise ValueError("缺少本机 OpenSandbox 服务密钥")
        self._connection = ConnectionConfig(
            domain=f"{HOST}:{self.port}",
            api_key=server["api_key"],
            disable_metrics=True,
        )

    async def create(self) -> Sandbox:
        """创建不挂载项目目录、不注入业务环境变量的临时实例。"""
        return await Sandbox.create(
            IMAGE,
            timeout=INSTANCE_TTL,
            connection_config=self._connection,
            env={},
        )

    async def create_pdf(self) -> Sandbox:
        """每份简历独占容器，不挂载宿主路径，也不继承应用凭证。"""
        return await Sandbox.create(
            PDF_IMAGE,
            resource={"cpu": "1", "memory": "256Mi"},
            timeout=INSTANCE_TTL,
            connection_config=self._connection,
            env={},
        )

    async def verify_deleted(self, sandbox_id: str) -> None:
        """按实例 ID 回查，只有服务端明确返回 404 才判定回收成功。"""
        async with await SandboxManager.create(self._connection) as manager:
            async with asyncio.timeout(DELETE_WAIT_SECONDS):
                while True:
                    try:
                        await manager.get_sandbox_info(sandbox_id)
                    except SandboxApiException as error:
                        if error.status_code == HTTPStatus.NOT_FOUND:
                            return
                        raise
                    await asyncio.sleep(POLL_SECONDS)
