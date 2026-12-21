"""Run a separate loopback PDP with the same policy as the demo."""

import os, shutil, subprocess, socket, time
from pathlib import Path
import pytest, httpx


@pytest.fixture(scope="session", autouse=True)
def pdp():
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
