"""合成 16 kHz 单声道 PCM。文本只来自服务端，浏览器无法注入指令。"""

import asyncio
import subprocess
from pathlib import Path

from livekit import rtc

HERE = Path(__file__).resolve().parent

SPEAK_TIMEOUT_SECONDS = 15  # 单次合成超时
MIN_PCM_BYTES = 640  # 少于一个音频帧视为合成失败
FRAME_BYTES = 640  # 每帧 20ms @16kHz 16bit mono


async def synthesize(text):
    """调用本地 PowerShell TTS 脚本，返回 PCM 字节。"""
    proc = await asyncio.to_thread(
        subprocess.run,
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(HERE / "speak.ps1"),
        ],
        input=text.encode("utf-8"),
        capture_output=True,
        timeout=SPEAK_TIMEOUT_SECONDS,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    pcm = proc.stdout
    if proc.returncode or len(pcm) < MIN_PCM_BYTES:
        raise RuntimeError("speech_failed")
    return pcm


async def frames(pcm):
    """把 PCM 字节流按帧产出为 AudioFrame 生成器。"""
    for idx in range(0, len(pcm), FRAME_BYTES):
        data = pcm[idx : idx + FRAME_BYTES]
        yield rtc.AudioFrame(data, 16_000, 1, len(data) // 2)
