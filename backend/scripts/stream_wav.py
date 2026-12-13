"""Simulate a field phone: stream a recorded WAV to /ws/live with clinic noise and a low-bandwidth codec.

Proves the judges' ask "low-bandwidth and noisy-clinic voice performance":
  python scripts/stream_wav.py --wav samples/asha_hindi.wav --noise samples/clinic_noise.wav --snr 5 --codec mulaw8k
  python scripts/stream_wav.py --wav samples/asha_marathi.wav --snr 0 --codec mulaw8k --jitter-ms 120

Prints transcripts, tool actions, response latency and measured kbps; saves the agent's reply audio.
WAV input: any mono/stereo 16-bit WAV; it is resampled to the codec rate.
If --noise is omitted, synthetic babble+fan noise is generated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
import wave
from pathlib import Path

import numpy as np
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.audio import mulaw_decode, mulaw_encode, resample  # noqa: E402


def read_wav(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as w:
        rate, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        if sw != 2:
            raise SystemExit("Need 16-bit WAV")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return data, rate


def synthetic_noise(n: int, rate: int, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n) / rate
    fan = 0.4 * np.sin(2 * np.pi * 120 * t) + 0.2 * np.sin(2 * np.pi * 240 * t)
    babble = np.convolve(rng.standard_normal(n), np.ones(40) / 40, mode="same") * 3
    bursts = (rng.random(n) < 0.0005).astype(float)
    horns = np.convolve(bursts, np.ones(int(rate * 0.3)), mode="same") * np.sin(2 * np.pi * 500 * t)
    return (fan + babble + 0.6 * horns).astype(np.float32)


def mix(speech: np.ndarray, noise: np.ndarray, snr_db: float) -> np.ndarray:
    noise = np.resize(noise, speech.size).astype(np.float32)
    ps = np.mean(speech.astype(np.float32) ** 2) + 1e-9
    pn = np.mean(noise ** 2) + 1e-9
    noise *= np.sqrt(ps / (pn * 10 ** (snr_db / 10)))
    return np.clip(speech + noise, -32768, 32767).astype(np.int16)


async def run(args: argparse.Namespace) -> None:
    speech, rate = read_wav(args.wav)
    link_rate = 8000 if args.codec == "mulaw8k" else 16000
    speech = resample(speech, rate, link_rate)
    noise = resample(read_wav(args.noise)[0], read_wav(args.noise)[1], link_rate) if args.noise else synthetic_noise(speech.size, link_rate)
    if args.snr is not None:
        speech = mix(speech, noise, args.snr)
    # add 2 s of (noisy) silence so the server VAD sees the end of the turn
    tail = mix(np.zeros(link_rate * 2, dtype=np.int16) + 1, noise, args.snr) if args.snr is not None else np.zeros(link_rate * 2, np.int16)
    speech = np.concatenate([speech, tail])

    chunk = int(link_rate * args.chunk_ms / 1000)
    out_audio = bytearray()
    t_sent_end = None
    first_audio_at = None
    up_bytes = 0

    async with websockets.connect(args.url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "start", "language": args.language, "codec": args.codec,
                                  "worker_id": "eval-bot", "noisy_mode": not args.quiet_mode}))
        print("<-", await ws.recv())

        async def sender():
            nonlocal t_sent_end, up_bytes
            for i in range(0, speech.size, chunk):
                block = speech[i:i + chunk]
                payload = mulaw_encode(block) if args.codec == "mulaw8k" else block.tobytes()
                up_bytes += len(payload)
                await ws.send(payload)
                delay = args.chunk_ms / 1000
                if args.jitter_ms:
                    delay += random.uniform(0, args.jitter_ms) / 1000
                await asyncio.sleep(delay)
            t_sent_end = time.monotonic()
            # keep the line open with silence while we wait for the agent
            silence = mulaw_encode(np.zeros(chunk, np.int16)) if args.codec == "mulaw8k" else bytes(chunk * 2)
            for _ in range(int(args.wait_s * 1000 / args.chunk_ms)):
                await ws.send(silence)
                await asyncio.sleep(args.chunk_ms / 1000)

        async def receiver():
            nonlocal first_audio_at
            while True:
                msg = await ws.recv()
                if isinstance(msg, bytes):
                    if first_audio_at is None:
                        first_audio_at = time.monotonic()
                    out_audio.extend(msg)
                    continue
                ev = json.loads(msg)
                if ev["type"] == "transcript":
                    print(f"[{ev['role']}] {ev['text']}", end="" if ev["role"] == "agent" else "\n", flush=True)
                elif ev["type"] in ("action", "risk", "handoff", "fhir", "latency", "bandwidth", "error"):
                    print(f"\n<- {ev['type']}: {json.dumps({k: v for k, v in ev.items() if k != 'type'}, ensure_ascii=False)[:300]}")

        send_task = asyncio.create_task(sender())
        recv_task = asyncio.create_task(receiver())
        await send_task
        recv_task.cancel()

    secs = speech.size / link_rate
    print("\n==== summary ====")
    print(f"codec={args.codec} snr={args.snr} dB jitter={args.jitter_ms} ms")
    print(f"uplink average: {up_bytes * 8 / 1000 / secs:.1f} kbps")
    if first_audio_at and t_sent_end:
        print(f"first agent audio {first_audio_at - t_sent_end:+.2f} s relative to end of input (negative = replied before tail silence ended)")
    if out_audio:
        out = Path(args.out)
        pcm = mulaw_decode(bytes(out_audio)) if args.codec == "mulaw8k" else np.frombuffer(bytes(out_audio), np.int16)
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(link_rate); w.writeframes(pcm.tobytes())
        print(f"agent reply saved to {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="ws://localhost:8080/ws/live")
    p.add_argument("--wav", required=True)
    p.add_argument("--noise")
    p.add_argument("--snr", type=float, default=5.0, help="speech-to-noise ratio in dB (lower = noisier)")
    p.add_argument("--codec", choices=["pcm16k", "mulaw8k"], default="mulaw8k")
    p.add_argument("--language", default="hi-IN")
    p.add_argument("--chunk-ms", type=int, default=100)
    p.add_argument("--jitter-ms", type=int, default=0, help="random extra delay per packet (bad network)")
    p.add_argument("--wait-s", type=float, default=12)
    p.add_argument("--quiet-mode", action="store_true", help="use normal (not noisy) VAD settings")
    p.add_argument("--out", default="agent_reply.wav")
    asyncio.run(run(p.parse_args()))
