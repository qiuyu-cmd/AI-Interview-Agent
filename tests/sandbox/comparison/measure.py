"""只在一次性容器里运行，记录解析子进程的资源，不输出简历正文。"""

import base64
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time

import pypdf

INPUT = Path("/tmp/resume.pdf")
# 使用同一个镜像和相同的页数、加密及文本限制。对照进程只调用文档提取函数。
PLAIN_WORKER = """
import base64, sys
sys.path.insert(0, "/opt/pdf")
import parse
try:
    text = parse._extract(parse.INPUT.read_bytes())
except ValueError:
    sys.exit(parse.INVALID_DOCUMENT)
print(base64.b64encode(text.encode()).decode())
print(".END")
"""


def main():
    """仅接收固定模式。对照组用标准输入接收由外部核验过的文件。"""
    mode = sys.argv[1]
    if mode == "control":
        INPUT.write_bytes(sys.stdin.buffer.read())
        INPUT.chmod(0o400)
        command = [sys.executable, "-I", "-B", "-c", PLAIN_WORKER]
    elif mode == "sandbox":
        command = [sys.executable, "-I", "-B", "/opt/pdf/parse.py"]
    else:
        raise ValueError("unknown mode")
    before = time.perf_counter()
    result = subprocess.run(command, capture_output=True, env={}, timeout=16)
    elapsed = time.perf_counter() - before
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    stats = {
        "sha256": hashlib.sha256(INPUT.read_bytes()).hexdigest(),
        "pypdf": pypdf.__version__,
        "exit_code": result.returncode,
        "parser_ms": round(elapsed * 1000, 2),
        "cpu_ms": round((usage.ru_utime + usage.ru_stime) * 1000, 2),
        "peak_rss_mib": round(usage.ru_maxrss / 1024, 2),
    }
    if result.returncode == 0:
        lines = result.stdout.splitlines()
        assert lines.pop() == b".END"
        text = base64.b64decode(b"".join(lines), validate=True)
        stats["chars"] = len(text.decode("utf-8"))
        stats["text_sha256"] = hashlib.sha256(text).hexdigest()
    print(json.dumps(stats), flush=True)
    if mode == "control" and sys.argv[2] == "delay":
        time.sleep(12)


if __name__ == "__main__":
    main()
