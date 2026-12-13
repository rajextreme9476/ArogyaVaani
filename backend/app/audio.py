"""Audio codecs for the low-bandwidth link between phone and server.

Gemini Live expects 16 kHz 16-bit mono PCM in and returns 24 kHz PCM out.
Codecs on the phone <-> server leg:
  pcm16k  : 16 kHz 16-bit PCM  (256 kbps up / 384 kbps down) – good Wi-Fi/4G
  mulaw8k : 8 kHz G.711 mu-law (64 kbps up / 64 kbps down)   – 2G/3G/weak 4G, same as a phone call
"""
from __future__ import annotations

import numpy as np

_BIAS = 0x84
_CLIP = 32635


def mulaw_encode(pcm16: np.ndarray) -> bytes:
    x = pcm16.astype(np.int32)
    sign = np.where(x < 0, 0x80, 0)
    x = np.minimum(np.abs(x), _CLIP) + _BIAS
    exponent = np.floor(np.log2(x)).astype(np.int32) - 7
    exponent = np.clip(exponent, 0, 7)
    mantissa = (x >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa) & 0xFF).astype(np.uint8).tobytes()


def mulaw_decode(data: bytes) -> np.ndarray:
    u = ~np.frombuffer(data, dtype=np.uint8).astype(np.int32) & 0xFF
    sign = u & 0x80
    exponent = (u >> 4) & 0x07
    mantissa = u & 0x0F
    x = (((mantissa << 3) + _BIAS) << exponent) - _BIAS
    return np.where(sign != 0, -x, x).astype(np.int16)


def resample(pcm16: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or pcm16.size == 0:
        return pcm16
    n_out = int(round(pcm16.size * dst_rate / src_rate))
    src_t = np.arange(pcm16.size) / src_rate
    dst_t = np.arange(n_out) / dst_rate
    if dst_rate < src_rate:  # crude anti-alias: moving average over the decimation factor
        k = max(1, int(round(src_rate / dst_rate)))
        pcm = np.convolve(pcm16.astype(np.float32), np.ones(k) / k, mode="same")
    else:
        pcm = pcm16.astype(np.float32)
    return np.clip(np.interp(dst_t, src_t, pcm), -32768, 32767).astype(np.int16)


class Codec:
    """Converts between the phone link codec and Gemini's PCM formats."""

    def __init__(self, name: str):
        if name not in ("pcm16k", "mulaw8k"):
            raise ValueError(f"unsupported codec {name}")
        self.name = name

    def to_gemini(self, payload: bytes) -> bytes:
        """Phone -> Gemini: returns 16 kHz PCM16 bytes."""
        if self.name == "pcm16k":
            return payload
        return resample(mulaw_decode(payload), 8000, 16000).tobytes()

    def to_phone(self, pcm24k: bytes) -> bytes:
        """Gemini (24 kHz PCM16) -> phone link codec."""
        pcm = np.frombuffer(pcm24k[: len(pcm24k) // 2 * 2], dtype=np.int16)
        if self.name == "pcm16k":
            return resample(pcm, 24000, 16000).tobytes()
        return mulaw_encode(resample(pcm, 24000, 8000))

    @property
    def phone_out_rate(self) -> int:
        return 16000 if self.name == "pcm16k" else 8000
