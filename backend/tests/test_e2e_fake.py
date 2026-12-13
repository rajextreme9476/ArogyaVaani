"""End-to-end: phone WebSocket -> (fake) Gemini Live -> tools -> FHIR -> doctor hand-off."""
import json

from fastapi.testclient import TestClient

from app.main import app


def _drain_until(ws, pred, limit=200):
    seen = []
    for _ in range(limit):
        m = ws.receive()
        if m.get("text"):
            ev = json.loads(m["text"])
            seen.append(ev)
            if pred(ev):
                return seen
    raise AssertionError(f"condition not met; saw {[e.get('type') for e in seen]}")


def test_high_risk_visit_creates_fhir_and_warm_handoff():
    client = TestClient(app)
    with client.websocket_connect("/ws/doctor") as doc:
        assert json.loads(doc.receive_text())["type"] == "snapshot"
        with client.websocket_connect("/ws/live") as phone:
            phone.send_text(json.dumps({"type": "start", "language": "hi-IN", "codec": "mulaw8k", "worker_id": "asha-007"}))
            ready = json.loads(phone.receive_text())
            assert ready["type"] == "ready" and ready["out_rate"] == 8000
            phone.send_text(json.dumps({"type": "text", "text": "Sunita ji 32 hafte, BP 150 by 100, sir dard"}))
            events = _drain_until(phone, lambda e: e.get("type") == "action" and e["name"] == "raise_referral")
            kinds = [e["type"] for e in events]
            assert "risk" in kinds and "fhir" in kinds and "handoff" in kinds
            fhir = next(e for e in events if e["type"] == "fhir")
            assert fhir["patient_ref"].startswith("Patient/")
            risk = next(e for e in events if e["type"] == "risk")
            assert risk["risk_level"] == "high" and risk["requires_doctor_handoff"]

            # doctor console got the hand-off; accept it and send an instruction
            ev = _drain_until_doc(doc, lambda e: e.get("type") == "handoff" and e.get("handoff", {}).get("status") == "waiting")
            hid = ev["handoff"]["handoff_id"]
            doc.send_text(json.dumps({"type": "accept", "handoff_id": hid, "doctor": "Dr. Mehta"}))
            _drain_until(phone, lambda e: e.get("type") == "handoff" and e.get("status") == "accepted")
            doc.send_text(json.dumps({"type": "message", "handoff_id": hid, "text": "Send her to PHC now, I will see her"}))
            got = _drain_until(phone, lambda e: e.get("type") == "transcript" and "Doctor ne kaha" in e.get("text", ""))
            assert any(e["type"] == "doctor_message" for e in got)
            phone.send_text(json.dumps({"type": "end"}))

    recs = client.get("/api/records").json()
    kinds = {r["resourceType"] for r in recs}
    assert {"Patient", "Encounter", "Observation", "RiskAssessment", "Appointment", "ServiceRequest"} <= kinds


def _drain_until_doc(ws, pred, limit=200):
    for _ in range(limit):
        ev = json.loads(ws.receive_text())
        if pred(ev):
            return ev
    raise AssertionError("doctor event not seen")


def test_health_and_assess_endpoints():
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"
    r = c.post("/api/assess", json={"visit_type": "newborn", "data": {"respiratory_rate": 66}}).json()
    assert r["risk_level"] == "high"
    assert c.get("/doctor").status_code == 200


def test_booking_before_record_autosaves_record():
    import asyncio
    from app.fhir import LocalFhirStore
    from app.hub import hub
    from app.tools import ToolExecutor
    import tempfile, pathlib

    store = LocalFhirStore(pathlib.Path(tempfile.mkdtemp()) / "f.json")
    call = hub.open_call("asha-x", "hi-IN", "pcm16k")
    ex = ToolExecutor(call, store)

    async def run():
        await ex.run("assess_danger_signs", {"visit_type": "anc", "patient_name": "Sunita Pawar",
                                             "systolic_bp": 150, "diastolic_bp": 100})
        r = await ex.run("book_phc_slot", {"urgency": "same_day", "reason": "High BP"})
        r2 = await ex.run("raise_referral", {"urgency": "same_day", "reason": "High BP"})
        return r, r2

    r, r2 = asyncio.run(run())
    assert r["status"] == "booked" and r2["status"] == "referral_raised"
    assert call.patient_ref and call.patient_ref.startswith("Patient/")
    kinds = {v["resourceType"] for v in store.resources.values()}
    assert {"Patient", "Encounter", "RiskAssessment", "Appointment", "ServiceRequest"} <= kinds


def test_high_risk_screening_saves_record_immediately():
    import asyncio, pathlib, tempfile
    from app.fhir import LocalFhirStore
    from app.hub import hub
    from app.tools import ToolExecutor

    store = LocalFhirStore(pathlib.Path(tempfile.mkdtemp()) / "f.json")
    call = hub.open_call("asha-y", "hi-IN", "pcm16k")
    ex = ToolExecutor(call, store)
    out = asyncio.run(ex.run("assess_danger_signs", {"visit_type": "anc", "patient_name": "Rekha",
                                                     "systolic_bp": 160, "diastolic_bp": 110}))
    assert out["record"]["status"] == "saved" and call.patient_ref
    again = asyncio.run(ex.run("create_visit_record", {"patient_name": "Rekha", "visit_type": "anc"}))
    assert again["status"] == "already_saved"
    low = ToolExecutor(hub.open_call("asha-z", "hi-IN", "pcm16k"), store)
    r = asyncio.run(low.run("assess_danger_signs", {"visit_type": "anc", "systolic_bp": 110, "diastolic_bp": 70}))
    assert "record" not in r and low.call.patient_ref is None
