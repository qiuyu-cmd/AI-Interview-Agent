"""Vosk 流式识别 + WebRTC VAD 断句。16 kHz 单声道 PCM。"""

import json
import math
import time
from array import array
from functools import lru_cache

import webrtcvad
from vosk import KaldiRecognizer, Model, SetLogLevel

from backend.settings import RUNTIME

SAMPLE_RATE = 16_000
BLOCK_BYTES = 3_200  # 每次喂给识别器的字节数（100ms @16kHz 16bit mono）
VAD_FRAME_BYTES = 640  # 20ms 一个 VAD 帧
VAD_AGGRESSIVENESS = 2  # VAD 激进程度 0-3
SILENCE_RESET_MS = 120  # 静音超过该值则重置语音累计
ONSET_SPEECH_MS = 240  # 累计语音达到该值判定为说话开始
SILENCE_END_MS = 1_500  # 静音超过该值判定一句话结束
MAX_SPEECH_SECONDS = 120  # 单段识别的最长时长，超时强制收尾


@lru_cache(maxsize=1)
def load_model():
    """加载中文小模型；进程内只加载一次。"""
    SetLogLevel(-1)
    return Model(str(RUNTIME / "vosk-model-small-cn-0.22"))


def _clean(text):
    """去掉识别结果中的空格（中文无需分词空格）。"""
    return text.replace(" ", "")


class Recognizer:
    """单路麦克风的流式识别器：缓冲 → VAD → 识别 → 断句。"""

    def __init__(self):
        self.rec = KaldiRecognizer(load_model(), SAMPLE_RATE)
        self.vad = webrtcvad.Vad(VAD_AGGRESSIVENESS)
        self.buf = bytearray()
        self.final = self.partial = ""
        self.silence = 0  # 当前连续静音毫秒数
        self.speech = 0  # 当前累计语音毫秒数
        self.onset = False  # 是否检测到说话开始
        self.level = 0  # 0-100 音量
        self.start = time.monotonic()

    def feed(self, pcm):
        """喂入一块 PCM。返回 True 表示产生了新的识别结果。"""
        self.buf.extend(pcm)
        if len(self.buf) < BLOCK_BYTES:
            return False
        samples = array("h", self.buf[:BLOCK_BYTES])
        rms = math.sqrt(sum(v * v for v in samples) / len(samples))
        # RMS 映射到 0-100 的感知音量。
        self.level = round(
            min(100, max(0, (20 * math.log10(rms / 32768 + 1e-7) + 70) * 1.67))
        )
        block = bytes(self.buf[:BLOCK_BYTES])
        del self.buf[:BLOCK_BYTES]
        # 按 20ms 帧独立测量真实语音，与 Vosk 的文本变化解耦。
        for i in range(0, BLOCK_BYTES, VAD_FRAME_BYTES):
            frame = block[i : i + VAD_FRAME_BYTES]
            if self.vad.is_speech(frame, SAMPLE_RATE):
                self.silence = 0
                self.speech += 20
            else:
                self.silence += 20
                if self.silence > SILENCE_RESET_MS:
                    self.speech = 0
            if self.speech >= ONSET_SPEECH_MS:
                self.onset = True
        if self.rec.AcceptWaveform(block):
            self.final += _clean(json.loads(self.rec.Result()).get("text", ""))
            self.partial = self.final
        else:
            partial = json.loads(self.rec.PartialResult()).get("partial", "")
            self.partial = self.final + _clean(partial)
        return True

    def ended(self):
        """是否应结束本轮识别：长静音，或超过单段时长上限。"""
        silence_done = self.silence >= SILENCE_END_MS and (
            self.onset or self.partial
        )
        over_time = time.monotonic() - self.start > MAX_SPEECH_SECONDS
        return bool(silence_done or over_time)

    def finish(self):
        """冲刷缓冲区，返回最终文本。"""
        if self.buf and self.rec.AcceptWaveform(bytes(self.buf)):
            self.final += _clean(json.loads(self.rec.Result()).get("text", ""))
        tail = json.loads(self.rec.FinalResult()).get("text", "")
        return self.final + _clean(tail)
