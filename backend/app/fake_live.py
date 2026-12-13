"""Offline stand-in for a Gemini Live session (GEMINI_MODE=fake).

Lets you demo the Android UI, FHIR creation and the doctor console without
cloud access, and powers the automated tests. It replays a scripted
high-risk ANC visit when the worker sends text or ~3 s of audio.
"""
from __future__ import annotations

import asyncio
import math
import struct
from types import SimpleNamespace as NS
from typing import Any, AsyncIterator

SCENARIO_ARGS = {
    "visit_type": "anc",
    "patient_name": "Sunita Pawar",
    "age_years": 24,
    "sex": "female",
    "gestational_age_weeks": 32,
    "systolic_bp": 150,
    "diastolic_bp": 100,
    "symptoms": ["severe headache", "swelling of face"],
    "notes": "32 weeks pregnant, BP 150/100 with headache and facial swelling",
}


def _tone(ms: int = 300, rate: int = 24000) -> bytes:
    n = int(rate * ms / 1000)
    return b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(n))


def _content(**kw: Any) -> NS:
    base = dict(interrupted=False, input_transcription=None, output_transcription=None, model_turn=None, turn_complete=False)
    base.update(kw)
    return NS(**base)


def _msg(server_content=None, tool_call=None) -> NS:
    return NS(server_content=server_content, tool_call=tool_call, session_resumption_update=None, go_away=None)


class FakeLiveSession:
    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.audio_bytes = 0
        self.stage = 0
        self.tool_responses: list[Any] = []
        self.texts: list[str] = []

    async def _say(self, text: str, user: str | None = None) -> None:
        if user:
            await self.queue.put(_msg(_content(input_transcription=NS(text=user))))
        await self.queue.put(_msg(_content(model_turn=NS(parts=[NS(inline_data=NS(data=_tone()))]),
                                           output_transcription=NS(text=text))))
        await self.queue.put(_msg(_content(turn_complete=True)))

    async def _call(self, name: str, args: dict, cid: str) -> None:
        await self.queue.put(_msg(tool_call=NS(function_calls=[NS(id=cid, name=name, args=args)])))

    async def _advance(self, user_text: str) -> None:
        if self.stage == 0:
            self.stage = 1
            await self._call("assess_danger_signs", {k: SCENARIO_ARGS[k] for k in
                                                     ("visit_type", "gestational_age_weeks", "systolic_bp", "diastolic_bp", "symptoms")}, "c1")

    async def send_realtime_input(self, *, audio=None, text=None, audio_stream_end=None, **_: Any) -> None:
        if text is not None:
            self.texts.append(text)
            if text.startswith("[DOCTOR]"):
                await self._say("Doctor ne kaha: " + text.split(":", 1)[-1].strip())
                return
            await self._advance(text)
        if audio is not None:
            self.audio_bytes += len(audio.data)
            if self.audio_bytes >= 16000 * 2 * 3 and self.stage == 0:  # ~3 s of speech
                await self._advance("(audio)")

    async def send_tool_response(self, *, function_responses) -> None:
        self.tool_responses.extend(function_responses)
        name = function_responses[0].name
        if name == "assess_danger_signs":
            await self._say("BP zyada hai aur sir dard hai – yeh khatre ka sanket ho sakta hai. Doctor ko bula rahi hoon. "
                            "Sunita Pawar, 24 saal, 32 hafte, BP 150 by 100 – sahi hai?",
                            user="Sunita ji 32 hafte ki hain, BP 150 by 100, sir dard aur chehre pe soojan hai")
            await self._call("create_visit_record", SCENARIO_ARGS, "c2")
        elif name == "create_visit_record":
            await self._call("book_phc_slot", {"urgency": "same_day", "reason": "High BP in pregnancy"}, "c3")
        elif name == "book_phc_slot":
            await self._call("raise_referral", {"urgency": "same_day", "reason": "High-risk pregnancy: BP 150/100"}, "c4")
        elif name == "raise_referral":
            await self._say("Record save ho gaya, aaj PHC mein slot book hai aur referral ban gaya. Doctor line par aa rahe hain.")

    def receive(self) -> AsyncIterator[Any]:
        async def gen():
            while True:
                msg = await self.queue.get()
                yield msg
                if msg.server_content is not None and msg.server_content.turn_complete:
                    return
        return gen()
