import numpy as np

from app.audio import Codec, mulaw_decode, mulaw_encode


def test_mulaw_roundtrip_error_is_small():
    t = np.arange(8000) / 8000
    pcm = (8000 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)
    back = mulaw_decode(mulaw_encode(pcm))
    snr = 10 * np.log10(np.mean(pcm.astype(float) ** 2) / np.mean((pcm.astype(float) - back) ** 2))
    assert snr > 30  # G.711 gives ~35-38 dB


def test_mulaw8k_link_uses_a_quarter_of_the_bandwidth():
    c = Codec("mulaw8k")
    phone_100ms = bytes(800)  # 100 ms of 8 kHz mu-law
    assert len(c.to_gemini(phone_100ms)) == 3200  # 100 ms of 16 kHz PCM16
    gemini_100ms = bytes(4800)  # 100 ms of 24 kHz PCM16
    assert len(c.to_phone(gemini_100ms)) == 800
    assert len(Codec("pcm16k").to_phone(gemini_100ms)) == 3200
