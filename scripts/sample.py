"""Create a synthetic test microphone source. Run from the project root."""

import asyncio, wave
from voice.tts import synthesize

if __name__ == "__main__":
    with wave.open(".runtime/answer.wav", "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "uncompressed"))
        output.writeframes(
            asyncio.run(synthesize("我负责开发一个项目，主要工作是提高系统性能。"))
            + bytes(32000)
        )

    with wave.open(".runtime/answer.wav","rb") as source, wave.open(".runtime/automatic.wav","wb") as test:
        test.setparams(source.getparams())
        test.writeframes(bytes(24000)+source.readframes(source.getnframes())+bytes(82000))
