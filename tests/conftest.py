"""Run a separate loopback PDP with the same policy as the demo."""

import os, shutil, subprocess, socket, time
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import pytest, httpx


def pytest_configure(config):
    """收集测试模块前完成隔离。任意模块都有可能先导入数据库并创建引擎。"""
    if "database.store" in sys.modules:
        raise pytest.UsageError("面试库已初始化，请在新的 pytest 进程中运行测试")
    directory = TemporaryDirectory(prefix="interview-pytest-")
    config.add_cleanup(directory.cleanup)
    env = pytest.MonkeyPatch()
    env.setenv("INTERVIEW_DB", str(Path(directory.name) / "sample.sqlite"))
    config.add_cleanup(env.undo)
    config._interview_test_db = Path(os.environ["INTERVIEW_DB"])

    def close_connections():
        store = sys.modules.get("database.store")
        if store is not None:
            store.engine.dispose()

    config.add_cleanup(close_connections)


@pytest.fixture(scope="session", autouse=True)
def pdp(request):
    store = sys.modules.get("database.store")
    if store is not None and store.db_path.resolve() != request.config._interview_test_db.resolve():
        pytest.fail("测试数据库隔离失败，禁止继续执行")
    root = Path(__file__).resolve().parents[1]
    # 换机器/运行目录时可用 INTERVIEW_OPA 指定 OPA 可执行文件；缺省用仓库自带的。
    opa = os.getenv("INTERVIEW_OPA") or str(root / ".runtime/opa.exe")
    if not Path(opa).is_file() and not shutil.which(opa):
        raise RuntimeError(f"OPA 不可用：{opa}，请设置 INTERVIEW_OPA")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    os.environ["INTERVIEW_OPA_PORT"] = port
    with subprocess.Popen(
        [
            opa,
            "run",
            "--server",
            f"--addr=127.0.0.1:{port}",
            "--authorization=basic",
            "--log-level=error",
            "security/opa",
        ],
        cwd=root,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as p:
        try:
            with httpx.Client(trust_env=False, timeout=0.5) as client:
                for _ in range(60):
                    if p.poll() is not None:
                        raise RuntimeError("OPA exited")
                    try:
                        if (
                            client.get(f"http://127.0.0.1:{port}/health").status_code
                            == 200
                        ):
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("OPA timeout")
            yield
        finally:
            p.terminate()
            os.environ.pop("INTERVIEW_OPA_PORT", None)
