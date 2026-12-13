"""Bridge: phone WebSocket <-> Gemini Live API session (+ tools, FHIR, doctor hand-off)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any, AsyncIterator

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from .audio import Codec
from .config import settings
from .fhir import FhirStore
from .hub import CallState, hub
from .prompts import system_instruction
from .tools import TOOLS, ToolExecutor

log = logging.getLogger("arogyavaani.live")


def live_config(language: str, worker_id: str, noisy: bool, resume_handle: str | None) -> types.LiveConnectConfig:
    vad = types.AutomaticActivityDetection(
        # In noisy clinics, LOW start sensitivity stops fans/traffic/chatter from triggering a turn,
        # and a longer silence window avoids cutting off slow speakers.
        start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW if noisy
        else types.StartSensitivity.START_SENSITIVITY_HIGH,
        end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW if noisy
        else types.EndSensitivity.END_SENSITIVITY_HIGH,
        prefix_padding_ms=300 if noisy else 100,
        silence_duration_ms=900 if noisy else 500,
    )
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=system_instruction(language, worker_id),
        tools=TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.voice_name)),
        ),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=vad,
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,  # barge-in
        ),
        # Survive network drops: the phone reconnects with this handle and the conversation continues.
        session_resumption=types.SessionResumptionConfig(handle=resume_handle),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


def make_client():
    from google import genai

    if settings.gemini_mode == "studio":
        return genai.Client(api_key=settings.gemini_api_key)
    return genai.Client(vertexai=True, project=settings.gcp_project, location=settings.gcp_location)


@contextlib.asynccontextmanager
async def open_session(config: types.LiveConnectConfig) -> AsyncIterator[Any]:
    if settings.gemini_mode == "fake":
        from .fake_live import FakeLiveSession

        yield FakeLiveSession()
        return
    client = make_client()
    async with client.aio.live.connect(model=settings.live_model, config=config) as session:
        yield session


class LiveBridge:
    def __init__(self, ws: WebSocket, store: FhirStore):
        self.ws = ws
        self.store = store
        self._send_lock = asyncio.Lock()
        self.session: Any = None
        self.call: CallState | None = None
        self.codec: Codec | None = None
        self.bytes_up = 0
        self.bytes_down = 0
        self._last_user_speech = 0.0
        self._turn_started_audio = False

    async def send_event(self, event: dict[str, Any]) -> None:
        async with self._send_lock:
            with contextlib.suppress(Exception):
                await self.ws.send_text(json.dumps(event, default=str))

    async def send_audio(self, payload: bytes) -> None:
        self.bytes_down += len(payload)
        async with self._send_lock:
            with contextlib.suppress(Exception):
                await self.ws.send_bytes(payload)

    async def relay_doctor(self, doctor: str, text: str) -> None:
        if self.session is not None:
            await self.session.send_realtime_input(text=f"[DOCTOR] {doctor}: {text}")

    async def run(self) -> None:
        await self.ws.accept()
        try:
            start = json.loads(await self.ws.receive_text())
        except (WebSocketDisconnect, json.JSONDecodeError):
            return
        if start.get("type") != "start":
            await self.ws.close(code=1002)
            return
        language = start.get("language", "hi-IN")
        worker_id = start.get("worker_id", "asha-demo")
        noisy = bool(start.get("noisy_mode", True))
        self.codec = Codec(start.get("codec", "pcm16k"))
        self.call = hub.open_call(worker_id, language, self.codec.name)
        self.call.send_to_app = self.send_event
        self.call.relay_doctor = self.relay_doctor
        executor = ToolExecutor(self.call, self.store)
        await hub.broadcast({"type": "call_started", "call": self.call.summary()})

        config = live_config(language, worker_id, noisy, start.get("resume_handle"))
        try:
            async with open_session(config) as session:
                self.session = session
                await self.send_event({"type": "ready", "call_id": self.call.call_id,
                                       "codec": self.codec.name, "out_rate": self.codec.phone_out_rate,
                                       "model": settings.live_model if settings.gemini_mode != "fake" else "fake"})
                up = asyncio.create_task(self._upstream())
                down = asyncio.create_task(self._downstream(executor))
                stats = asyncio.create_task(self._stats())
                done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
                for t in pending | {stats}:
                    t.cancel()
                for t in done:
                    if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                        raise t.exception()
        except Exception as exc:  # noqa: BLE001
            log.exception("live session failed")
            await self.send_event({"type": "error", "message": str(exc)})
        finally:
            self.session = None
            await hub.close_call(self.call.call_id)
            with contextlib.suppress(Exception):
                await self.ws.close()

    async def _upstream(self) -> None:
        assert self.codec and self.call
        while True:
            msg = await self.ws.receive()
            if msg["type"] == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes") is not None:
                data = msg["bytes"]
                self.bytes_up += len(data)
                pcm = self.codec.to_gemini(data)
                await self.session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
            elif msg.get("text") is not None:
                event = json.loads(msg["text"])
                if event.get("type") == "text":
                    await hub.add_transcript(self.call, "user", event.get("text", ""))
                    await self.session.send_realtime_input(text=event.get("text", ""))
                elif event.get("type") == "audio_end":
                    await self.session.send_realtime_input(audio_stream_end=True)
                elif event.get("type") == "end":
                    return

    async def _downstream(self, executor: ToolExecutor) -> None:
        assert self.codec and self.call
        while True:
            async for msg in self.session.receive():
                sc = msg.server_content
                if sc is not None:
                    if sc.interrupted:
                        self._turn_started_audio = False
                        await self.send_event({"type": "interrupted"})
                    if sc.input_transcription and sc.input_transcription.text:
                        self._last_user_speech = time.monotonic()
                        await self.send_event({"type": "transcript", "role": "user", "text": sc.input_transcription.text})
                        await hub.add_transcript(self.call, "user", sc.input_transcription.text)
                    if sc.output_transcription and sc.output_transcription.text:
                        await self.send_event({"type": "transcript", "role": "agent", "text": sc.output_transcription.text})
                        await hub.add_transcript(self.call, "agent", sc.output_transcription.text)
                    if sc.model_turn:
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                if not self._turn_started_audio and self._last_user_speech:
                                    self._turn_started_audio = True
                                    ms = int((time.monotonic() - self._last_user_speech) * 1000)
                                    await self.send_event({"type": "latency", "ms": ms})
                                await self.send_audio(self.codec.to_phone(part.inline_data.data))
                    if sc.turn_complete:
                        self._turn_started_audio = False
                        await self.send_event({"type": "turn_complete"})
                if msg.tool_call:
                    responses = []
                    for fc in msg.tool_call.function_calls or []:
                        result = await executor.run(fc.name, dict(fc.args or {}))
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                    await self.session.send_tool_response(function_responses=responses)
                if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                    await self.send_event({"type": "resume_handle", "handle": msg.session_resumption_update.new_handle})
                if msg.go_away:
                    await self.send_event({"type": "go_away", "time_left": str(msg.go_away.time_left)})

    async def _stats(self) -> None:
        last_up = last_down = 0
        while True:
            await asyncio.sleep(2)
            up_kbps = (self.bytes_up - last_up) * 8 / 2000
            down_kbps = (self.bytes_down - last_down) * 8 / 2000
            last_up, last_down = self.bytes_up, self.bytes_down
            await self.send_event({"type": "bandwidth", "up_kbps": round(up_kbps, 1), "down_kbps": round(down_kbps, 1)})
