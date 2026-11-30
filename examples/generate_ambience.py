"""Generate six seconds of stereo ambience for the WAV examples."""

import math
from pathlib import Path
import struct
import sys
import wave


def generate(path):
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, 8000, 0, "NONE", ""))
        frames = bytearray()
        for index in range(48000):
            angle = 2 * math.pi * index / 80
            frames.extend(
                struct.pack(
                    "<hh", round(8000 * math.sin(angle)), round(4000 * math.cos(angle))
                )
            )
        output.writeframes(frames)


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("ambience.wav"))
