"""Raw PCM helpers for the real-time path: format description, WAV header stripping, re-framing,
tones (the dump "bleep") and silence. Everything is little-endian signed 16-bit PCM."""
from __future__ import annotations

import io
import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AudioFormat:
    sample_rate: int = 44100
    channels: int = 1
    sample_width: int = 2          # bytes per sample (s16)

    @property
    def bytes_per_second(self) -> int:
        return self.sample_rate * self.channels * self.sample_width

    @property
    def block_align(self) -> int:
        return self.channels * self.sample_width

    def frame_bytes(self, ms: float) -> int:
        """Bytes in `ms` of audio, rounded down to whole sample frames."""
        n = int(self.bytes_per_second * ms / 1000)
        return n - n % self.block_align

    def seconds(self, nbytes: int) -> float:
        return nbytes / self.bytes_per_second


TTS_FORMAT = AudioFormat(44100, 1, 2)       # what tts.base.TTSEngine writes
CALLER_FORMAT = AudioFormat(16000, 1, 2)    # typical ASR / WebRTC-downsampled caller audio


def silence(seconds: float, fmt: AudioFormat = TTS_FORMAT) -> bytes:
    return bytes(fmt.frame_bytes(seconds * 1000))


def tone(freq: float, seconds: float, fmt: AudioFormat = TTS_FORMAT, amp: float = 0.3) -> bytes:
    """Sine tone with 5 ms fades (the classic 'bleep' when a caller is dumped)."""
    n = int(fmt.sample_rate * seconds)
    fade = max(1, int(fmt.sample_rate * 0.005))
    out = bytearray()
    for i in range(n):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        v = int(32767 * amp * env * math.sin(2 * math.pi * freq * i / fmt.sample_rate))
        out += struct.pack("<h", v) * fmt.channels
    return bytes(out)


def strip_wav_header(data: bytes) -> tuple[bytes, AudioFormat | None]:
    """If `data` starts with a RIFF/WAVE header, return (payload after the 'data' chunk header, format).
    Otherwise return (data, None). Works on a partial file (first streamed chunk)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data, None
    pos, fmt = 12, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            _, ch, sr, _, _, bits = struct.unpack("<HHIIHH", data[pos + 8:pos + 24])
            fmt = AudioFormat(sr, ch, bits // 8)
        elif cid == b"data":
            return data[pos + 8:], fmt
        pos += 8 + size + (size & 1)
    return b"", fmt


class Reframer:
    """Turns arbitrary-size byte chunks into fixed-size frames (e.g. 20 ms) for sinks / WebRTC."""

    def __init__(self, frame_bytes: int):
        self.frame_bytes = frame_bytes
        self._buf = bytearray()

    def push(self, data: bytes) -> list[bytes]:
        self._buf += data
        out = []
        while len(self._buf) >= self.frame_bytes:
            out.append(bytes(self._buf[:self.frame_bytes]))
            del self._buf[:self.frame_bytes]
        return out

    def flush(self) -> list[bytes]:
        """Remaining bytes zero-padded to one full frame (or nothing)."""
        if not self._buf:
            return []
        frame = bytes(self._buf) + bytes(self.frame_bytes - len(self._buf))
        self._buf.clear()
        return [frame]


def resample_mono(pcm: bytes, src: AudioFormat, dst: AudioFormat) -> bytes:
    """Linear-interpolation resample of mono s16 (good enough to put 16 kHz caller audio into a
    44.1 kHz delay line; use a proper resampler / Liquidsoap for production audio)."""
    if src == dst or not pcm:
        return pcm
    if src.channels != 1 or dst.channels != 1 or src.sample_width != 2 or dst.sample_width != 2:
        raise ValueError("resample_mono only handles mono s16")
    import numpy as np
    x = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16).astype(np.float32)
    n = int(round(len(x) * dst.sample_rate / src.sample_rate))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x) if len(x) > 1 else np.repeat(x, n)
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()


def write_wav(path: Path, pcm: bytes, fmt: AudioFormat) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(fmt.channels); w.setsampwidth(fmt.sample_width); w.setframerate(fmt.sample_rate)
        w.writeframes(pcm)
    return Path(path)


def wav_bytes(pcm: bytes, fmt: AudioFormat) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(fmt.channels); w.setsampwidth(fmt.sample_width); w.setframerate(fmt.sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()
