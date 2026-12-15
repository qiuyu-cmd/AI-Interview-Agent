"""Vosk streaming recognition with WebRTC VAD endpointing, 16 kHz mono."""

import json, math, time
from array import array
from functools import lru_cache
import webrtcvad
from vosk import Model, KaldiRecognizer, SetLogLevel
from backend.settings import RUNTIME


@lru_cache(maxsize=1)
def load_model():
    SetLogLevel(-1)
    return Model(str(RUNTIME / "vosk-model-small-cn-0.22"))


class Recognizer:
    def __init__(self):
        self.rec = KaldiRecognizer(load_model(), 16000)
        self.vad = webrtcvad.Vad(2)
        self.buf = bytearray()
        self.final = self.partial = ""
        self.silence = 0
        self.speech = 0
        self.onset = False
        self.level = 0
        self.start = time.monotonic()

    def feed(self, pcm):
        self.buf.extend(pcm)
        if len(self.buf) < 3200:
            return False
        samples = array("h", self.buf[:3200])
        rms = math.sqrt(sum(v * v for v in samples) / len(samples))
        self.level = round(
            min(100, max(0, (20 * math.log10(rms / 32768 + 1e-7) + 70) * 1.67))
        )
        block = bytes(self.buf[:3200])
        del self.buf[:3200]
        # Five 20 ms frames. Measure actual speech, independently of Vosk text changes.
        for i in range(0, 3200, 640):
            if self.vad.is_speech(block[i : i + 640], 16000):
                self.silence = 0
                self.speech += 20
            else:
                self.silence += 20
                if self.silence > 120:
                    self.speech = 0
            if self.speech >= 240:
                self.onset = True
        if self.rec.AcceptWaveform(block):
            self.final += json.loads(self.rec.Result()).get("text", "").replace(" ", "")
            self.partial = self.final
        else:
            self.partial = self.final + json.loads(self.rec.PartialResult()).get(
                "partial", ""
            ).replace(" ", "")
        return True

    def ended(self):
        return bool(
            (self.silence >= 1500 and (self.onset or self.partial))
            or time.monotonic() - self.start > 120
        )

    def finish(self):
        if self.buf and self.rec.AcceptWaveform(bytes(self.buf)):
            self.final += json.loads(self.rec.Result()).get("text", "").replace(" ", "")
        return self.final + json.loads(self.rec.FinalResult()).get("text", "").replace(
            " ", ""
        )
