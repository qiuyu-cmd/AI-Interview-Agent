"""Synthesize 16 kHz mono PCM, without taking instructions from the browser."""

import asyncio
from pathlib import Path
from livekit import rtc

HERE = Path(__file__).resolve().parent


async def synthesize(text):
    # Close the pipes in the worker thread even if playback is interrupted.
    import subprocess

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
        timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    pcm = proc.stdout
    if proc.returncode or len(pcm) < 640:
        raise RuntimeError("speech_failed")
    return pcm


async def frames(pcm):
    for idx in range(0, len(pcm), 640):
        data = pcm[idx : idx + 640]
        yield rtc.AudioFrame(data, 16000, 1, len(data) // 2)
