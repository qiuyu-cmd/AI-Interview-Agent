"""PDF 沙箱协议与失效拒绝测试。"""

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sandbox import pdf


def test_output_contract():
    """只接受完整、有限且无空字符的 UTF-8 文本。"""
    data = base64.b64encode("虚构简历".encode()).decode()
    assert pdf._decode(data + ".END") == "虚构简历"
    for bad in (
        data,
        "////.END",
        "?.END",
        "AA==.END",
        "x" * (pdf.MAX_ENCODED + 1) + ".END",
    ):
        with pytest.raises(pdf.PdfUnavailable):
            pdf._decode(bad)


def test_no_environment(monkeypatch, tmp_path):
    """缺少沙箱配置时必须拒绝，不能走本机解析器。"""
    monkeypatch.setenv("INTERVIEW_SANDBOX_HOME", str(tmp_path))
    with pytest.raises(pdf.PdfUnavailable):
        pdf.extract_pdf(b"%PDF-1.7")


def test_bad_input():
    """无效输入不申请容器。"""
    for raw in (b"demo", b"%PDF-" + bytes(pdf.MAX_BYTES)):
        with pytest.raises(pdf.InvalidPdf):
            pdf.extract_pdf(raw)


@pytest.mark.parametrize(
    "code, expected",
    [
        (22, pdf.InvalidPdf),
        (23, pdf.InvalidPdf),
        (24, pdf.InvalidPdf),
        (25, pdf.PdfUnavailable),
        (137, pdf.PdfUnavailable),
    ],
)
def test_worker_failure(code, expected):
    """解析限制和运行环境异常分别上报，忽略失败任务的输出。"""
    box = SimpleNamespace(id="demo", files=AsyncMock(), commands=AsyncMock())
    box.commands.run.return_value = SimpleNamespace(exit_code=code, error=True)
    with pytest.raises(expected):
        asyncio.run(pdf._parse(box, b"%PDF-1.7"))
    (command,) = box.commands.run.await_args.args
    assert command == list(pdf.COMMAND)
    assert box.commands.run.await_args.kwargs["opts"].uid == pdf.PARSER_UID
