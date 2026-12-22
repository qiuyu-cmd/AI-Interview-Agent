"""在独立 pytest 进程中复现 PDF 对照实验，不改变在线上传服务。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import statistics
import subprocess
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from opensandbox.models import WriteEntry
from opensandbox.models.execd import RunCommandOpts

from sandbox import pdf
from sandbox.lifecycle import run_task
from sandbox.lifecycle import TaskTimeout
from sandbox.local_server import local_server
from sandbox.runtime import LocalRuntime
from sandbox.runtime import PDF_IMAGE

HERE = Path(__file__).resolve().parent
WORKER = (HERE / "measure.py").read_text(encoding="utf-8")
CONTROL_SECONDS = 30  # 仅保护本地测试机，对照进程也不能无限运行。
PROBE_INTERVAL = 0.3
DELAY = 12  # 只在附加实验里延迟回传，PDF 自身不触发等待。
CASES = {
    "normal": (
        HERE.parent / "chinese.pdf",
        "ee3d97dd9326dbedfc7b111c138f4b0a452b1fc096e39e2a75ac425e2fe43102",
    ),
    "over_limit": (
        HERE / "resume-21-pages.pdf",
        "ffbefbd532fce0aa2df858a60a4e67124d72ee3807c5544a2746cbc96dea77a8",
    ),
}


def _control(raw, delay):
    # 不把对照实现暴露给业务。Docker 无网络、无宿主挂载、只读根目录。
    name = "resume-control-" + uuid.uuid4().hex
    command = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "-i",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:size=8m,mode=1777",
        "--user",
        "65534:65534",
        "--cpus=1",
        "--memory=512m",
        "--pids-limit=32",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        PDF_IMAGE,
        "python",
        "-B",
        "-c",
        WORKER,
        "control",
        "delay" if delay else "normal",
    ]
    try:
        run = subprocess.run(
            command, input=raw, capture_output=True, timeout=CONTROL_SECONDS, check=True
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], timeout=10, check=False)
        raise
    remaining = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "name=" + name], timeout=10
    )
    assert not remaining.strip()
    return dict(json.loads(run.stdout), cleanup="docker --rm", id=name)


async def _protected(runtime, raw, delay):
    stats = {}

    async def execute(box):
        stats["id"] = box.id
        await box.files.write_files(
            [WriteEntry(path=pdf.INPUT_PATH, data=raw, mode=400, owner="nobody")]
        )
        result = await box.commands.run(
            ["/usr/local/bin/python", "-B", "-c", WORKER, "sandbox"],
            opts=RunCommandOpts(
                uid=pdf.PARSER_UID, gid=pdf.PARSER_UID, working_directory="/tmp"
            ),
        )
        if result.exit_code != 0 or result.error:
            raise RuntimeError("测量进程退出异常", result.exit_code)
        stats.update(json.loads("".join(row.text for row in result.logs.stdout)))
        if delay:
            # 保留解析测量值，在沙箱内部模拟结果迟迟不返回。
            await box.commands.run(
                ["sleep", str(DELAY)],
                opts=RunCommandOpts(uid=pdf.PARSER_UID, gid=pdf.PARSER_UID),
            )

    try:
        await run_task(runtime.create_pdf, execute, timeout_seconds=pdf.PARSE_SECONDS)
    except TaskTimeout:
        assert delay and stats.get("exit_code") == 0
        stats["timed_out"] = True
    await runtime.verify_deleted(stats["id"])
    stats["cleanup"] = "OpenSandbox 404"
    return stats


def _probe(client, stop):
    samples = []
    while not stop.is_set():
        start = time.perf_counter()
        response = client.get("/api/session")
        assert response.status_code == 200
        samples.append((time.perf_counter() - start) * 1000)
        stop.wait(PROBE_INTERVAL)
    return samples


def _measure(client, runtime, case, mode, raw):
    delay = case == "delay"
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        monitor = pool.submit(_probe, client, stop)
        start = time.perf_counter()
        try:
            if mode == "control":
                stats = _control(raw, delay)
            else:
                stats = asyncio.run(_protected(runtime, raw, delay))
        finally:
            elapsed = time.perf_counter() - start
            stop.set()
        samples = monitor.result()
    stats.update(
        case=case,
        mode=mode,
        lifecycle_s=round(elapsed, 2),
        probe_count=len(samples),
        probe_median_ms=round(statistics.median(samples), 2),
        probe_max_ms=round(max(samples), 2),
    )
    assert stats["sha256"] == sha256(raw).hexdigest()
    assert stats["exit_code"] == (22 if case == "over_limit" else 0)
    assert stats.get("timed_out", False) == (mode == "sandbox" and delay)
    print(case, mode, stats, flush=True)
    return stats


@pytest.mark.skipif(os.getenv("RUN_PDF_COMPARE") != "1", reason="显式运行本机隔离对照")
def test_isolation_comparison(tmp_path, monkeypatch):
    """测试限定的两份合成文件，固定四组实测和两组延迟模拟。"""
    monkeypatch.setenv("INTERVIEW_DB", str(tmp_path / "compare.sqlite"))
    # 数据库路径必须在导入应用前设置。
    from backend.api import app
    from database.store import engine

    assert Path(engine.url.database).resolve().parent == tmp_path.resolve()
    config = Path(os.getenv("INTERVIEW_SANDBOX_HOME", pdf.DEFAULT_HOME)) / "local.toml"
    runtime = LocalRuntime(config)
    inputs = {}
    for key, (path, expected) in CASES.items():
        inputs[key] = path.read_bytes()
        assert sha256(inputs[key]).hexdigest() == expected
    results = []
    with TestClient(app) as client:
        assert client.post("/api/session", json={"user_id": "hr"}).is_success
        with local_server(config, runtime.port, required_image=PDF_IMAGE):
            for case in ("normal", "over_limit", "delay"):
                raw = inputs["normal" if case == "delay" else case]
                for mode in ("control", "sandbox"):
                    results.append(_measure(client, runtime, case, mode, raw))
                assert results[-1].get("text_sha256") == results[-2].get("text_sha256")
                assert results[-1]["pypdf"] == results[-2]["pypdf"]
        # 再经生产路由上传，避免只验证实验驱动。
        status = {}
        for key, raw in inputs.items():
            resp = client.post("/api/hr/extract?filename=resume.pdf", content=raw)
            status[key] = resp.status_code
            if key == "normal":
                assert (
                    sha256(resp.json()["content"].encode()).hexdigest()
                    == results[0]["text_sha256"]
                )
        assert status == {"normal": 200, "over_limit": 422}
    engine.dispose()
    report = {"cases": results, "hr_upload": status}
    (HERE / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
