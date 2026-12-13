"""Shared state between live calls and the doctor console (warm hand-off)."""
from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from fastapi import WebSocket

EventSink = Callable[[dict[str, Any]], Awaitable[None]]
DoctorRelay = Callable[[str, str], Awaitable[None]]  # (doctor_name, text)


@dataclass
class CallState:
    call_id: str
    worker_id: str
    language: str
    codec: str
    started: float = field(default_factory=time.time)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    patient_ref: str | None = None
    patient_name: str | None = None
    risk_level: str = "unknown"
    records: list[str] = field(default_factory=list)
    send_to_app: EventSink | None = None
    relay_doctor: DoctorRelay | None = None
    handoff_id: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "worker_id": self.worker_id,
            "language": self.language,
            "codec": self.codec,
            "started": self.started,
            "patient_ref": self.patient_ref,
            "patient_name": self.patient_name,
            "risk_level": self.risk_level,
            "records": self.records,
            "handoff_id": self.handoff_id,
        }


@dataclass
class Handoff:
    handoff_id: str
    call_id: str
    reason: str
    summary: str
    risk_level: str
    patient_ref: str | None
    status: str = "waiting"  # waiting -> accepted -> closed
    doctor: str | None = None
    created: float = field(default_factory=time.time)
    accepted_at: float | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class Hub:
    def __init__(self) -> None:
        self.calls: dict[str, CallState] = {}
        self.handoffs: dict[str, Handoff] = {}
        self.doctors: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    # ---- calls -------------------------------------------------------
    def open_call(self, worker_id: str, language: str, codec: str) -> CallState:
        call = CallState(call_id=uuid.uuid4().hex[:8], worker_id=worker_id, language=language, codec=codec)
        self.calls[call.call_id] = call
        return call

    async def close_call(self, call_id: str) -> None:
        call = self.calls.pop(call_id, None)
        if call:
            await self.broadcast({"type": "call_ended", "call_id": call_id})

    async def add_transcript(self, call: CallState, role: str, text: str) -> None:
        if not text.strip():
            return
        item = {"role": role, "text": text, "ts": time.time()}
        if call.transcript and call.transcript[-1]["role"] == role and time.time() - call.transcript[-1]["ts"] < 4:
            call.transcript[-1]["text"] += text
            call.transcript[-1]["ts"] = item["ts"]
        else:
            call.transcript.append(item)
        await self.broadcast({"type": "transcript", "call_id": call.call_id, "role": role, "text": text})

    # ---- hand-off ----------------------------------------------------
    async def request_handoff(self, call: CallState, reason: str, summary: str) -> Handoff:
        if call.handoff_id and call.handoff_id in self.handoffs:
            h = self.handoffs[call.handoff_id]
            if h.status != "closed":
                h.reason, h.summary, h.risk_level = reason, summary, call.risk_level
                await self.broadcast({"type": "handoff", "handoff": h.to_dict(), "call": call.summary()})
                return h
        h = Handoff(
            handoff_id=uuid.uuid4().hex[:8],
            call_id=call.call_id,
            reason=reason,
            summary=summary,
            risk_level=call.risk_level,
            patient_ref=call.patient_ref,
        )
        self.handoffs[h.handoff_id] = h
        call.handoff_id = h.handoff_id
        await self.broadcast({"type": "handoff", "handoff": h.to_dict(), "call": call.summary(),
                              "transcript": call.transcript[-20:]})
        return h

    async def accept(self, handoff_id: str, doctor: str) -> Handoff | None:
        h = self.handoffs.get(handoff_id)
        if not h:
            return None
        h.status, h.doctor, h.accepted_at = "accepted", doctor, time.time()
        call = self.calls.get(h.call_id)
        if call and call.send_to_app:
            await call.send_to_app({"type": "handoff", "status": "accepted", "doctor": doctor,
                                    "wait_seconds": round(h.accepted_at - h.created, 1)})
        await self.broadcast({"type": "handoff", "handoff": h.to_dict()})
        return h

    async def doctor_message(self, handoff_id: str, text: str) -> bool:
        h = self.handoffs.get(handoff_id)
        if not h or h.status != "accepted":
            return False
        h.messages.append({"from": h.doctor, "text": text, "ts": time.time()})
        call = self.calls.get(h.call_id)
        if call:
            if call.send_to_app:
                await call.send_to_app({"type": "doctor_message", "doctor": h.doctor, "text": text})
            if call.relay_doctor:
                await call.relay_doctor(h.doctor or "Doctor", text)
        await self.broadcast({"type": "doctor_message", "handoff_id": handoff_id, "text": text})
        return True

    async def close_handoff(self, handoff_id: str) -> None:
        h = self.handoffs.get(handoff_id)
        if h:
            h.status = "closed"
            call = self.calls.get(h.call_id)
            if call and call.send_to_app:
                await call.send_to_app({"type": "handoff", "status": "closed", "doctor": h.doctor})
            await self.broadcast({"type": "handoff", "handoff": h.to_dict()})

    # ---- doctor console sockets ---------------------------------------
    async def broadcast(self, event: dict[str, Any]) -> None:
        dead = []
        for ws in list(self.doctors):
            try:
                await ws.send_json(event)
            except Exception:  # noqa: BLE001 - socket gone
                dead.append(ws)
        for ws in dead:
            self.doctors.discard(ws)

    def snapshot(self) -> dict[str, Any]:
        return {
            "calls": [c.summary() | {"transcript": c.transcript[-20:]} for c in self.calls.values()],
            "handoffs": [h.to_dict() for h in self.handoffs.values()],
        }


hub = Hub()
