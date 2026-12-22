"""仅在专用容器内以非特权用户解析一份 PDF。"""

import base64
import codecs
import errno
import io
import logging
import os
from pathlib import Path
import resource
import socket
import stat
import sys
import warnings

# pypdf 延迟加载压缩流模块，需在禁用文件访问之前完成导入。
import pypdf.filters
import pyseccomp
from pypdf import PdfReader

INPUT = Path("/tmp/resume.pdf")
MAX_BYTES = 5 * 1024 * 1024  # 与上传入口保持一致。
MAX_PAGES = 20
MAX_CHARS = 20_000
MEMORY_BYTES = 256 * 1024 * 1024  # cgroup 总内存上限。
PARSER_BYTES = 192 * 1024 * 1024  # 为 execd 留出空间。
INVALID_DOCUMENT = 22
TOO_LONG = 23
LIMIT_REACHED = 24
UNSAFE_RUNTIME = 25
# 只允许 Python 处理内存、时钟和信号所需的操作，禁止打开路径或创建套接字。
SYSCALLS = (
    "brk",
    "mmap",
    "munmap",
    "mremap",
    "mprotect",
    "madvise",
    "futex",
    "clock_gettime",
    "gettimeofday",
    "getrandom",
    "getpid",
    "gettid",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "sigaltstack",
    "close",
    "exit",
    "exit_group",
    "sched_yield",
    "restart_syscall",
)


def _restrict() -> None:
    if os.geteuid() != 65534 or os.getegid() != 65534:
        raise RuntimeError
    limits = Path("/sys/fs/cgroup")
    memory = int((limits / "memory.max").read_text())
    quota, period = map(int, (limits / "cpu.max").read_text().split())
    if memory > MEMORY_BYTES or not 0 < quota <= period:
        raise RuntimeError
    resource.setrlimit(resource.RLIMIT_AS, (PARSER_BYTES, PARSER_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    policy = pyseccomp.SyscallFilter(defaction=pyseccomp.ERRNO(errno.EPERM))
    for call in SYSCALLS:
        policy.add_rule(pyseccomp.ALLOW, call)
    policy.add_rule(pyseccomp.ALLOW, "write", pyseccomp.Arg(0, pyseccomp.EQ, 1))
    policy.load()


def _self_check() -> None:
    # 先验证拒绝行为，再让解析器接触输入，防止隔离失效时静默放行。
    for operation in (socket.socket, lambda: open("/etc/hostname", "rb")):
        try:
            handle = operation()
        except PermissionError:
            continue
        handle.close()
        raise RuntimeError


def _extract(raw: bytes) -> str:
    pdf = PdfReader(io.BytesIO(raw))
    if pdf.is_encrypted or len(pdf.pages) > MAX_PAGES:
        raise ValueError
    pages = []
    for page in pdf.pages:
        pages.append((page.extract_text() or "").replace("\x00", ""))
        if sum(map(len, pages)) > MAX_CHARS:
            raise OverflowError
    return "\n".join(pages).strip()


def main() -> int:
    """先关停不必要的进程能力，再解析内存字节，仅返回编码后的正文。"""
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    try:
        # 解析后不能再打开文件，常用 PDF 字符集需提前加载。
        for name in (
            "utf-16-be",
            "utf-16-le",
            "charmap",  # 嵌入字体的 ToUnicode 字符映射需要此编码。
            "cp1252",
            "mac_roman",
            "gb18030",
            "gbk",
            "gb2312",
            "big5",
            "shift_jis",
            "cp949",
            "utf-32-be",
        ):
            codecs.lookup(name)
        with INPUT.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o400:
                return UNSAFE_RUNTIME
            raw = stream.read(MAX_BYTES + 1)
        _restrict()
        _self_check()
    except Exception:
        return UNSAFE_RUNTIME
    try:
        if len(raw) > MAX_BYTES or not raw.startswith(b"%PDF-"):
            return INVALID_DOCUMENT
        content = _extract(raw)
        if len(content) > MAX_CHARS:
            return TOO_LONG
        # 单一受限输出通道，分行避免超出命令日志的单行限制。
        data = base64.b64encode(content.encode("utf-8"))
        for start in range(0, len(data), 4096):
            sys.stdout.buffer.write(data[start : start + 4096] + b"\n")
        sys.stdout.buffer.write(b".END\n")
        sys.stdout.buffer.flush()
        return 0
    except (MemoryError, RecursionError):
        return LIMIT_REACHED
    except OverflowError:
        return TOO_LONG
    except Exception:
        return INVALID_DOCUMENT


if __name__ == "__main__":
    sys.exit(main())
