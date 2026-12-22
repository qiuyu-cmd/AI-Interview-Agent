"""独立的 OpenSandbox 任务生命周期管理，导入时不启动服务。"""

from .lifecycle import run_task

__all__ = ["run_task"]
