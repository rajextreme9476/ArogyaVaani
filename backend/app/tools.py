"""Function tools the Gemini Live agent can call, and their executors."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from google.genai import types

from . import protocols
from .config import settings
from .fhir import (
    FhirStore,
    appointment_resource,
    build_visit_bundle,
    communication_request_resource,
    service_request_resource,
)
from .hub import CallState, hub

IST = timezone(timedelta(hours=5, minutes=30))

_VITAL_PROPS = {
    "systolic_bp": types.Schema(type="NUMBER", description="Systolic BP in mmHg (first number of '150 by 100')."),
    "diastolic_bp": types.Schema(type="NUMBER", description="Diastolic BP in mmHg (second number)."),
    "temperature_c": types.Schema(type="NUMBER", description="Temperature in °C. Convert °F to °C."),
    "pulse": types.Schema(type="NUMBER", description="Pulse per minute."),
    "respiratory_rate": types.Schema(type="NUMBER", description="Breaths per minute (counted for 1 full minute)."),
    "spo2": types.Schema(type="NUMBER", description="Oxygen saturation %."),
    "weight_kg": types.Schema(type="NUMBER", description="Weight in kg."),
    "hemoglobin": types.Schema(type="NUMBER", description="Haemoglobin g/dL."),
    "gestational_age_weeks": types.Schema(type="NUMBER", description="Weeks of pregnancy (mahina x 4.3 if months given)."),
    "child_age_months": types.Schema(type="NUMBER", description="Age of baby/child in months (days/30 for newborns)."),
    "symptoms": types.Schema(
        type="ARRAY",
        items=types.Schema(type="STRING"),
        description="Symptoms translated to short ENGLISH phrases, e.g. 'severe headache', 'swelling of face', 'not feeding'.",
    ),
}
_VISIT_TYPE = types.Schema(type="STRING", enum=list(protocols.VISIT_TYPES),
                           description="anc=pregnancy, postnatal=after delivery, newborn=<2 months, child=2 months-5 years.")

FUNCTION_DECLARATIONS = [
    types.FunctionDeclaration(
        name="assess_danger_signs",
        description=(
            "Screen the vitals and symptoms heard so far against MoHFW/IMNCI/HBNC protocol danger signs. "
            "Call this as soon as you have any vital sign or symptom. Returns risk level, matched danger "
            "signs with protocol citations, and the only next steps you may suggest."
        ),
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "visit_type": _VISIT_TYPE,
                "patient_name": types.Schema(type="STRING", description="Patient name if already heard."),
                "age_years": types.Schema(type="NUMBER"),
                **_VITAL_PROPS,
            },
            required=["visit_type"],
        ),
    ),
    types.FunctionDeclaration(
        name="create_visit_record",
        description=(
            "Create the FHIR visit record (Patient, Encounter, vitals Observations, RiskAssessment) after "
            "reading the summary back and the worker confirming it is correct."
        ),
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "patient_name": types.Schema(type="STRING", description="Patient name as spoken, in Latin script."),
                "age_years": types.Schema(type="NUMBER"),
                "sex": types.Schema(type="STRING", enum=["female", "male", "other"]),
                "phone": types.Schema(type="STRING"),
                "abha_id": types.Schema(type="STRING", description="ABHA health ID if spoken."),
                "visit_type": _VISIT_TYPE,
                "notes": types.Schema(type="STRING", description="One-line English summary of the visit."),
                **_VITAL_PROPS,
            },
            required=["patient_name", "visit_type"],
        ),
    ),
    types.FunctionDeclaration(
        name="request_doctor_handoff",
        description=(
            "Warm hand-off: alert the on-duty doctor with a case summary and keep the worker on the line. "
            "REQUIRED whenever risk is high or emergency, or the worker asks a clinical question you must not answer."
        ),
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "reason": types.Schema(type="STRING", description="Short English reason, e.g. 'BP 150/100 at 32 weeks with headache'."),
                "summary": types.Schema(type="STRING", description="2-3 line English SBAR summary for the doctor."),
            },
            required=["reason", "summary"],
        ),
    ),
    types.FunctionDeclaration(
        name="book_phc_slot",
        description="Book an appointment slot at the PHC for the current patient.",
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "urgency": types.Schema(type="STRING", enum=["emergency", "same_day", "routine"]),
                "reason": types.Schema(type="STRING"),
                "facility": types.Schema(type="STRING", description="Facility name if the worker named one."),
            },
            required=["urgency", "reason"],
        ),
    ),
    types.FunctionDeclaration(
        name="raise_referral",
        description="Raise a referral (FHIR ServiceRequest) to a higher facility for the current patient.",
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "urgency": types.Schema(type="STRING", enum=["emergency", "same_day", "routine"]),
                "reason": types.Schema(type="STRING"),
                "facility": types.Schema(type="STRING"),
            },
            required=["urgency", "reason"],
        ),
    ),
    types.FunctionDeclaration(
        name="schedule_followup_call",
        description="Schedule an outbound follow-up voice call to the patient in their language.",
        parameters=types.Schema(
            type="OBJECT",
            properties={
                "days_from_now": types.Schema(type="INTEGER"),
                "purpose": types.Schema(type="STRING"),
            },
            required=["days_from_now", "purpose"],
        ),
    ),
    types.FunctionDeclaration(
        name="lookup_protocol",
        description="Look up government protocol guidance (visit schedules, immunisation, scope of advice). Cite the source.",
        parameters=types.Schema(type="OBJECT", properties={"query": types.Schema(type="STRING")}, required=["query"]),
    ),
]

TOOLS = [types.Tool(function_declarations=FUNCTION_DECLARATIONS)]


def _next_slot(urgency: str) -> datetime:
    now = datetime.now(IST)
    if urgency in ("emergency", "same_day"):
        slot = now + timedelta(minutes=45)
        slot = slot.replace(minute=0 if slot.minute < 30 else 30, second=0, microsecond=0) + timedelta(minutes=30)
        return slot
    day = now + timedelta(days=1)
    return day.replace(hour=10, minute=0, second=0, microsecond=0)


class ToolExecutor:
    """Executes tool calls for one live call; emits UI events for every action."""

    def __init__(self, call: CallState, store: FhirStore):
        self.call = call
        self.store = store
        self.last_assessment: protocols.Assessment | None = None
        self.visit_args: dict[str, Any] = {}

    async def _emit(self, event: dict[str, Any]) -> None:
        if self.call.send_to_app:
            await self.call.send_to_app(event)
        await hub.broadcast(event | {"call_id": self.call.call_id})

    async def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return {"error": f"unknown tool {name}"}
        try:
            result = await handler(args or {})
        except Exception as exc:  # noqa: BLE001 - report to the model, keep call alive
            result = {"error": str(exc)}
        await self._emit({"type": "action", "name": name, "args": args, "result": result})
        return result

    async def _apply_assessment(self, a: protocols.Assessment) -> None:
        self.last_assessment = a
        self.call.risk_level = a.risk_level
        await self._emit({"type": "risk", **a.to_dict()})

    async def _auto_handoff(self, a: protocols.Assessment, context: str) -> dict[str, Any] | None:
        if not (settings.auto_handoff_on_high_risk and a.requires_doctor):
            return None
        signs = "; ".join(f.label for f in a.findings)
        h = await hub.request_handoff(self.call, reason=signs, summary=f"{context}. Danger signs: {signs}")
        await self._emit({"type": "handoff", "status": h.status, "handoff_id": h.handoff_id})
        return {"handoff_id": h.handoff_id, "status": h.status}

    # ---- tools ---------------------------------------------------------
    async def _t_assess_danger_signs(self, args: dict[str, Any]) -> dict[str, Any]:
        self.visit_args.update({k: v for k, v in args.items() if v not in (None, "", [])})
        a = protocols.assess(args.get("visit_type", "general"), args)
        await self._apply_assessment(a)
        out = a.to_dict()
        if a.requires_doctor and not self.call.patient_ref:
            # Safety-critical: save the record now so the doctor sees it during the hand-off.
            saved = await self._t_create_visit_record(
                {"notes": f"Auto-saved on {a.risk_level}-risk screening ({args.get('visit_type')} visit)"})
            await self._emit({"type": "action", "name": "create_visit_record", "args": {}, "result": saved})
            out["record"] = {"status": "saved", "patient_ref": self.call.patient_ref,
                             "note": "Record already saved – do not call create_visit_record again; go on to booking and referral."}
        handoff = await self._auto_handoff(a, f"Screening during {args.get('visit_type')} visit")
        if handoff:
            out["doctor_handoff"] = handoff | {"note": "Doctor has been alerted automatically. Tell the worker a doctor is joining."}
        return out

    async def _t_create_visit_record(self, args: dict[str, Any]) -> dict[str, Any]:
        self.visit_args.update({k: v for k, v in args.items() if v not in (None, "", [])})
        if self.call.patient_ref:
            return {"status": "already_saved", "patient_ref": self.call.patient_ref,
                    "resources_created": self.call.records}
        args = dict(self.visit_args)
        args.setdefault("patient_name", "Unnamed patient")
        a = protocols.assess(args.get("visit_type", "general"), args)
        await self._apply_assessment(a)
        bundle = build_visit_bundle(args, a, self.call.worker_id)
        refs = await self.store.transaction(bundle)
        patient_ref = next((r for r in refs if r.startswith("Patient/")), None)
        self.call.patient_ref = patient_ref
        self.call.patient_name = args.get("patient_name")
        self.call.records.extend(refs)
        await self._emit({"type": "fhir", "resources": refs, "patient_ref": patient_ref})
        out = {"status": "saved", "patient_ref": patient_ref, "resources_created": refs, "risk": a.to_dict()}
        handoff = await self._auto_handoff(a, f"{args.get('patient_name')} – {args.get('notes', '')}")
        if handoff:
            out["doctor_handoff"] = handoff
        return out

    async def _t_request_doctor_handoff(self, args: dict[str, Any]) -> dict[str, Any]:
        h = await hub.request_handoff(self.call, args.get("reason", ""), args.get("summary", ""))
        await self._emit({"type": "handoff", "status": h.status, "handoff_id": h.handoff_id})
        return {"handoff_id": h.handoff_id, "status": h.status,
                "note": "Tell the worker the doctor has been alerted and to stay on the line."}

    async def _patient(self) -> str:
        if not self.call.patient_ref:
            if not self.visit_args:
                raise ValueError("No patient details yet – ask for them and call create_visit_record first.")
            saved = await self._t_create_visit_record(
                {"notes": self.visit_args.get("notes") or "Auto-saved before booking/referral"})
            await self._emit({"type": "action", "name": "create_visit_record", "args": {}, "result": saved})
        return self.call.patient_ref

    async def _t_book_phc_slot(self, args: dict[str, Any]) -> dict[str, Any]:
        facility = args.get("facility") or settings.default_facility
        start = _next_slot(args.get("urgency", "routine"))
        ref = await self.store.create(appointment_resource(await self._patient(), facility, start,
                                                           args.get("urgency", "routine"), args.get("reason", "")))
        self.call.records.append(ref)
        return {"status": "booked", "appointment_ref": ref, "facility": facility,
                "time_local": start.strftime("%d %b, %I:%M %p")}

    async def _t_raise_referral(self, args: dict[str, Any]) -> dict[str, Any]:
        facility = args.get("facility") or settings.default_facility
        ref = await self.store.create(service_request_resource(await self._patient(), facility,
                                                               args.get("reason", ""), args.get("urgency", "routine")))
        self.call.records.append(ref)
        return {"status": "referral_raised", "service_request_ref": ref, "facility": facility}

    async def _t_schedule_followup_call(self, args: dict[str, Any]) -> dict[str, Any]:
        days = int(args.get("days_from_now", 1) or 1)
        when = (datetime.now(IST) + timedelta(days=days)).replace(hour=10, minute=0, second=0, microsecond=0)
        ref = await self.store.create(communication_request_resource(await self._patient(), when, args.get("purpose", "")))
        self.call.records.append(ref)
        return {"status": "scheduled", "ref": ref, "when_local": when.strftime("%d %b, %I:%M %p")}

    async def _t_lookup_protocol(self, args: dict[str, Any]) -> dict[str, Any]:
        hits = protocols.search(args.get("query", ""))
        return {"results": hits} if hits else {"results": [], "note": "No protocol found – ask the doctor."}
