"""用固定的合成任务验证本机沙箱生命周期。"""

import asyncio
import logging
import os
from pathlib import Path
import sys

from opensandbox import Sandbox

from .lifecycle import DEFAULT_TASK_SECONDS
from .lifecycle import run_task
from .lifecycle import TaskTimeout
from .local_server import local_server
from .runtime import LocalRuntime

CONFIG = Path(sys.prefix).parent / "local.toml"
SHORT_SECONDS = 1.0  # 用比测试命令更短的时限触发取消。
FAILURE_CODE = 7  # 验证远端命令非零退出码能被正确识别。


class ExpectedExit(Exception):
    """远端已返回预定的非零退出码。"""


async def _verify(
    runtime: LocalRuntime, name: str, command: str, seconds: float
) -> None:
    sandbox_id = ""

    async def execute(box: Sandbox) -> str:
        nonlocal sandbox_id
        sandbox_id = box.id
        print(f"[{name}] 创建实例 {sandbox_id}")
        result = await box.commands.run(command)
        if result.exit_code == FAILURE_CODE:
            raise ExpectedExit
        if result.error or result.exit_code != 0:
            raise RuntimeError(f"命令退出码异常 {result.exit_code}")
        return "".join(row.text for row in result.logs.stdout).strip()

    try:
        output = await run_task(runtime.create, execute, timeout_seconds=seconds)
    finally:
        if sandbox_id:
            await runtime.verify_deleted(sandbox_id)
            print(f"[{name}] 按 ID 回查，实例已删除")
    if output != "sandbox-ok":
        raise RuntimeError("命令输出与预期不符")
    print(f"[{name}] PASS  {output}")


async def _verify_all(runtime: LocalRuntime) -> None:
    await _verify(runtime, "正常执行", "echo sandbox-ok", DEFAULT_TASK_SECONDS)
    try:
        await _verify(runtime, "命令失败", "exit 7", DEFAULT_TASK_SECONDS)
    except ExpectedExit:
        print(f"[命令失败] PASS  捕获预期退出码 {FAILURE_CODE}")
    else:
        raise RuntimeError("未检测到命令失败")

    try:
        await _verify(runtime, "任务超时", "sleep 5", SHORT_SECONDS)
    except TaskTimeout:
        print("[任务超时] PASS  已触发任务时限")
    else:
        raise RuntimeError("未检测到任务超时")


def main() -> int:
    """运行三组实验，任何异常结果都以非零状态退出。"""
    # 删除后回查预期得到 404，避免 SDK 将它显示为异常警告。其他错误仍抛出。
    logging.getLogger("opensandbox.adapters.sandboxes_adapter").setLevel(logging.ERROR)
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    try:
        runtime = LocalRuntime(CONFIG)
        print("正在检查 Docker 并启动本机 OpenSandbox…")
        with local_server(CONFIG, runtime.port):
            asyncio.run(_verify_all(runtime))
    except Exception as error:
        # 不直接输出 SDK 错误正文或配置值，以免包含凭证。
        detail = str(error) if type(error) is RuntimeError else type(error).__name__
        print(f"验证未通过，{detail.rstrip('。')}。请检查本机配置及服务日志。")
        return 1
    print("3/3 验证通过，本次临时服务已关闭。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
