"""在两只断网的一次性容器中复核解析进程限制，仅读取固定合成样例。"""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import uuid

HERE = Path(__file__).resolve().parent
EXPECTED = "ee3d97dd9326dbedfc7b111c138f4b0a452b1fc096e39e2a75ac425e2fe43102"
# 只预留无法读写的地址范围，不向内存填充数据。两组都禁用外部网络。
PROBE = """
import codecs
import errno
import json
import mmap
import os
import resource
import socket
import sys
from pathlib import Path
sys.path.insert(0, "/opt/pdf")
import parse

mode = sys.argv[1]
raw = sys.stdin.buffer.read()
marker = Path("/tmp/synthetic-check.txt")
marker.write_bytes(b"test-only")
for name in ("charmap","utf-16-be","utf-16-le","cp1252","mac_roman","gbk","gb18030"):
    codecs.lookup(name)
if mode == "protected":
    parse._restrict()
    parse._self_check()
text = parse._extract(raw)
result = {"chars": len(text)}
try:
    with marker.open("rb") as handle:
        result["marker"] = "opened"
except PermissionError:
    result["marker"] = "EPERM"
try:
    with socket.socket() as sock:
        result["socket"] = "created"
except PermissionError:
    result["socket"] = "EPERM"
try:
    with mmap.mmap(-1, 200 * 1024**2, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS, prot=0):
        result["address_space"] = "reserved"
except OSError as exc:
    if exc.errno != errno.ENOMEM:
        raise
    result["address_space"] = "ENOMEM"
print(json.dumps(result))
"""


def main():
    """复用解析镜像里的真实限制，仅读取测试文件，不发起网络连接。"""
    raw = (HERE.parent / "chinese.pdf").read_bytes()
    if sha256(raw).hexdigest() != EXPECTED:
        raise ValueError("测试样例已改变")
    results = {}
    for mode in ("control", "protected"):
        name = "pdf-policy-check-" + uuid.uuid4().hex
        command = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--name",
            name,
            "--network=none",
            "--read-only",
            "--cpus=1",
            "--memory=256m",
            "--tmpfs",
            "/tmp:size=2m,mode=1777",
            "--cap-drop=ALL",
            "--pids-limit=16",
            "--security-opt=no-new-privileges",
            "--user",
            "65534:65534",
            "-i",
            "interview-pdf:1",
            "python",
            "-I",
            "-B",
            "-c",
            PROBE,
            mode,
        ]
        try:
            output = subprocess.check_output(command, input=raw, timeout=30)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", name], timeout=10, check=False)
            raise
        results[mode] = json.loads(output)
    print(results)
    assert results["control"] == {
        "chars": 805,
        "marker": "opened",
        "socket": "created",
        "address_space": "reserved",
    }
    assert results["protected"] == {
        "chars": 805,
        "marker": "EPERM",
        "socket": "EPERM",
        "address_space": "ENOMEM",
    }
    (HERE / "limits.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
