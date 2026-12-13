"""ArogyaVaani backend – run with:  uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from . import protocols
from .config import settings
from .fhir import make_store
from .hub import hub
from .live import LiveBridge

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).resolve().parent / "static"

app = FastAPI(title="ArogyaVaani", version="0.1.0")
store = make_store(settings)


@app.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse("/doctor")


@app.get("/doctor")
async def doctor_console() -> FileResponse:
    return FileResponse(STATIC / "doctor.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "gemini_mode": settings.gemini_mode, "live_model": settings.live_model,
            "fhir_backend": settings.fhir_backend, "active_calls": len(hub.calls)}


class AssessRequest(BaseModel):
    visit_type: str = "general"
    data: dict[str, Any] = {}


@app.post("/api/assess")
async def assess(req: AssessRequest) -> dict[str, Any]:
    return protocols.assess(req.visit_type, req.data).to_dict()


@app.get("/api/state")
async def state() -> dict[str, Any]:
    return hub.snapshot()


@app.get("/api/records")
async def records(limit: int = 50) -> list[dict]:
    return await store.list_recent(limit)


@app.get("/api/fhir/{rtype}/{rid}")
async def fhir_read(rtype: str, rid: str) -> dict:
    res = await store.read(f"{rtype}/{rid}")
    if res is None:
        raise HTTPException(404, "not found")
    return res


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket) -> None:
    await LiveBridge(ws, store).run()


@app.websocket("/ws/doctor")
async def ws_doctor(ws: WebSocket) -> None:
    await ws.accept()
    hub.doctors.add(ws)
    await ws.send_json({"type": "snapshot", **hub.snapshot()})
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "accept":
                await hub.accept(msg["handoff_id"], msg.get("doctor", "Dr. On-duty"))
            elif kind == "message":
                await hub.doctor_message(msg["handoff_id"], msg.get("text", ""))
            elif kind == "close":
                await hub.close_handoff(msg["handoff_id"])
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.doctors.discard(ws)
