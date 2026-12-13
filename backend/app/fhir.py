"""FHIR R4 record creation.

`build_visit_bundle` turns one spoken visit into a FHIR transaction Bundle
(Patient, Encounter, Observations, RiskAssessment). Stores:
  * LocalFhirStore      – in-memory + JSON file, for laptop demos
  * HealthcareFhirStore – Google Cloud Healthcare API FHIR store
Both return the server-assigned resource references so the app and the doctor
console can show the record being created live.
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

import httpx

from .protocols import Assessment

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"

VITAL_CODES = {
    "temperature_c": ("8310-5", "Body temperature", "Cel"),
    "pulse": ("8867-4", "Heart rate", "/min"),
    "respiratory_rate": ("9279-1", "Respiratory rate", "/min"),
    "spo2": ("59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry", "%"),
    "weight_kg": ("29463-7", "Body weight", "kg"),
    "hemoglobin": ("718-7", "Hemoglobin [Mass/volume] in Blood", "g/dL"),
    "gestational_age_weeks": ("11884-4", "Gestational age Estimated", "wk"),
}
VISIT_TYPE_TEXT = {
    "anc": "Antenatal home visit",
    "postnatal": "Postnatal home visit",
    "newborn": "Home-based newborn care visit",
    "child": "Child health home visit",
    "general": "General community health visit",
}
RISK_PROB = {"low": "low", "moderate": "moderate", "high": "high", "emergency": "certain"}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _urn() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def _obs(subject: str, encounter: str, code: str, display: str, value: float | None = None,
         unit: str | None = None, components: list[dict] | None = None, text: str | None = None) -> dict:
    res: dict[str, Any] = {
        "resourceType": "Observation",
        "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                  "code": "vital-signs" if code != "symptom" else "survey"}]}],
        "code": {"coding": [{"system": LOINC, "code": code, "display": display}] if code != "symptom" else [],
                 "text": display},
        "subject": {"reference": subject},
        "encounter": {"reference": encounter},
        "effectiveDateTime": now_iso(),
    }
    if value is not None:
        res["valueQuantity"] = {"value": value, "unit": unit, "system": "http://unitsofmeasure.org", "code": unit}
    if components:
        res["component"] = components
    if text:
        res["valueString"] = text
    return res


def build_visit_bundle(visit: dict[str, Any], assessment: Assessment, worker_id: str) -> dict[str, Any]:
    """Build a FHIR R4 transaction bundle for one visit."""
    p_urn, e_urn = _urn(), _urn()
    name = (visit.get("patient_name") or "Unknown").strip()
    parts = name.split()
    patient: dict[str, Any] = {
        "resourceType": "Patient",
        "name": [{"text": name, "given": parts[:1], "family": " ".join(parts[1:]) or None}],
        "gender": {"f": "female", "m": "male"}.get(str(visit.get("sex", "")).lower()[:1], "unknown"),
    }
    if visit.get("age_years"):
        try:
            birth_year = datetime.now().year - int(float(visit["age_years"]))
            patient["birthDate"] = str(birth_year)
        except (TypeError, ValueError):
            pass
    if visit.get("phone"):
        patient["telecom"] = [{"system": "phone", "value": str(visit["phone"])}]
    if visit.get("abha_id"):
        patient["identifier"] = [{"system": "https://healthid.ndhm.gov.in", "value": str(visit["abha_id"])}]
    patient["name"][0] = {k: v for k, v in patient["name"][0].items() if v}

    visit_type = visit.get("visit_type", "general")
    encounter = {
        "resourceType": "Encounter",
        "status": "finished",
        "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "HH", "display": "home health"},
        "type": [{"text": VISIT_TYPE_TEXT.get(visit_type, "Community health visit")}],
        "subject": {"reference": p_urn},
        "period": {"start": now_iso(), "end": now_iso()},
        "participant": [{"individual": {"display": f"ASHA {worker_id}"}}],
        "reasonCode": [{"text": visit.get("notes") or VISIT_TYPE_TEXT.get(visit_type, "")}],
    }

    entries = [("Patient", p_urn, patient), ("Encounter", e_urn, encounter)]
    sbp, dbp = visit.get("systolic_bp"), visit.get("diastolic_bp")
    if sbp or dbp:
        comps = []
        if sbp:
            comps.append({"code": {"coding": [{"system": LOINC, "code": "8480-6", "display": "Systolic blood pressure"}]},
                          "valueQuantity": {"value": float(sbp), "unit": "mm[Hg]", "system": "http://unitsofmeasure.org", "code": "mm[Hg]"}})
        if dbp:
            comps.append({"code": {"coding": [{"system": LOINC, "code": "8462-4", "display": "Diastolic blood pressure"}]},
                          "valueQuantity": {"value": float(dbp), "unit": "mm[Hg]", "system": "http://unitsofmeasure.org", "code": "mm[Hg]"}})
        entries.append(("Observation", _urn(), _obs(p_urn, e_urn, "85354-9", "Blood pressure panel", components=comps)))
    for key, (code, display, unit) in VITAL_CODES.items():
        if visit.get(key) not in (None, ""):
            try:
                entries.append(("Observation", _urn(), _obs(p_urn, e_urn, code, display, float(visit[key]), unit)))
            except (TypeError, ValueError):
                continue
    for symptom in visit.get("symptoms") or []:
        entries.append(("Observation", _urn(), _obs(p_urn, e_urn, "symptom", "Reported symptom", text=symptom)))

    risk = {
        "resourceType": "RiskAssessment",
        "status": "final",
        "subject": {"reference": p_urn},
        "encounter": {"reference": e_urn},
        "occurrenceDateTime": now_iso(),
        "method": {"text": "ArogyaVaani protocol screening (MoHFW / IMNCI / HBNC danger signs)"},
        "prediction": [{
            "outcome": {"text": f.label},
            "qualitativeRisk": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/risk-probability",
                                             "code": RISK_PROB.get(f.risk, "moderate")}], "text": f.risk},
            "rationale": f"{f.rule_id}: {f.source}",
        } for f in assessment.findings] or [{"outcome": {"text": "No danger signs identified"},
                                              "qualitativeRisk": {"text": "low"}}],
        "note": [{"text": "Screening only – not a diagnosis. Clinical decisions by Medical Officer."}],
    }
    entries.append(("RiskAssessment", _urn(), risk))

    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [{"fullUrl": urn, "resource": res, "request": {"method": "POST", "url": rtype}}
                  for rtype, urn, res in entries],
    }


def appointment_resource(patient_ref: str, facility: str, start: datetime, urgency: str, reason: str) -> dict:
    return {
        "resourceType": "Appointment",
        "status": "booked",
        "priority": 1 if urgency in ("emergency", "same_day") else 5,
        "description": reason,
        "start": start.replace(microsecond=0).isoformat(),
        "end": (start + timedelta(minutes=15)).replace(microsecond=0).isoformat(),
        "participant": [
            {"actor": {"reference": patient_ref}, "status": "accepted"},
            {"actor": {"display": facility}, "status": "accepted"},
        ],
    }


def service_request_resource(patient_ref: str, facility: str, reason: str, urgency: str) -> dict:
    return {
        "resourceType": "ServiceRequest",
        "status": "active",
        "intent": "order",
        "priority": {"emergency": "stat", "same_day": "urgent"}.get(urgency, "routine"),
        "code": {"coding": [{"system": SNOMED, "code": "3457005", "display": "Patient referral"}]},
        "subject": {"reference": patient_ref},
        "authoredOn": now_iso(),
        "performer": [{"display": facility}],
        "reasonCode": [{"text": reason}],
    }


def communication_request_resource(patient_ref: str, when: datetime, purpose: str) -> dict:
    return {
        "resourceType": "CommunicationRequest",
        "status": "active",
        "subject": {"reference": patient_ref},
        "occurrenceDateTime": when.replace(microsecond=0).isoformat(),
        "medium": [{"text": "Outbound voice call (ArogyaVaani)"}],
        "payload": [{"contentString": purpose}],
    }


class FhirStore(Protocol):
    async def transaction(self, bundle: dict) -> list[str]: ...
    async def create(self, resource: dict) -> str: ...
    async def read(self, ref: str) -> dict | None: ...
    async def list_recent(self, limit: int = 50) -> list[dict]: ...


class LocalFhirStore:
    """In-memory FHIR store with JSON persistence (resolves urn:uuid references like a real server)."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.resources: dict[str, dict] = {}
        if path.exists():
            try:
                self.resources = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.resources = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.resources, indent=1), encoding="utf-8")

    def _store(self, resource: dict) -> str:
        rid = uuid.uuid4().hex[:12]
        resource = dict(resource, id=rid, meta={"lastUpdated": now_iso(), "versionId": "1"})
        ref = f"{resource['resourceType']}/{rid}"
        self.resources[ref] = resource
        return ref

    async def transaction(self, bundle: dict) -> list[str]:
        with self._lock:
            mapping: dict[str, str] = {}
            refs: list[str] = []
            pending = []
            for entry in bundle["entry"]:
                rid = uuid.uuid4().hex[:12]
                ref = f"{entry['resource']['resourceType']}/{rid}"
                mapping[entry["fullUrl"]] = ref
                pending.append((ref, rid, entry["resource"]))
            for ref, rid, res in pending:
                text = json.dumps(res)
                for urn, real in mapping.items():
                    text = text.replace(urn, real)
                stored = json.loads(text)
                stored.update(id=rid, meta={"lastUpdated": now_iso(), "versionId": "1"})
                self.resources[ref] = stored
                refs.append(ref)
            self._save()
            return refs

    async def create(self, resource: dict) -> str:
        with self._lock:
            ref = self._store(resource)
            self._save()
            return ref

    async def read(self, ref: str) -> dict | None:
        return self.resources.get(ref)

    async def list_recent(self, limit: int = 50) -> list[dict]:
        items = list(self.resources.values())
        items.sort(key=lambda r: r.get("meta", {}).get("lastUpdated", ""), reverse=True)
        return items[:limit]


class HealthcareFhirStore:
    """Google Cloud Healthcare API FHIR R4 store (uses Application Default Credentials)."""

    def __init__(self, base_url: str):
        import google.auth
        import google.auth.transport.requests

        self.base_url = base_url.rstrip("/")
        self._creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        self._req = google.auth.transport.requests.Request()

    def _headers(self) -> dict[str, str]:
        if not self._creds.valid:
            self._creds.refresh(self._req)
        return {"Authorization": f"Bearer {self._creds.token}", "Content-Type": "application/fhir+json"}

    async def _call(self, method: str, url: str, body: dict | None = None) -> dict:
        headers = await asyncio.to_thread(self._headers)
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.request(method, url, headers=headers, json=body)
            resp.raise_for_status()
            return resp.json()

    async def transaction(self, bundle: dict) -> list[str]:
        data = await self._call("POST", self.base_url, bundle)
        refs = []
        for entry in data.get("entry", []):
            loc = entry.get("response", {}).get("location", "")
            # location looks like .../fhir/Patient/<id>/_history/<v>
            tail = loc.split("/fhir/")[-1].split("/_history")[0]
            refs.append(tail)
        return refs

    async def create(self, resource: dict) -> str:
        data = await self._call("POST", f"{self.base_url}/{resource['resourceType']}", resource)
        return f"{data['resourceType']}/{data['id']}"

    async def read(self, ref: str) -> dict | None:
        try:
            return await self._call("GET", f"{self.base_url}/{ref}")
        except httpx.HTTPStatusError:
            return None

    async def list_recent(self, limit: int = 50) -> list[dict]:
        out: list[dict] = []
        for rtype in ("RiskAssessment", "Appointment", "ServiceRequest", "Patient"):
            data = await self._call("GET", f"{self.base_url}/{rtype}?_sort=-_lastUpdated&_count={limit}")
            out.extend(e["resource"] for e in data.get("entry", []))
        out.sort(key=lambda r: r.get("meta", {}).get("lastUpdated", ""), reverse=True)
        return out[:limit]


def make_store(settings) -> FhirStore:
    if settings.fhir_backend == "healthcare":
        return HealthcareFhirStore(settings.fhir_base_url)
    return LocalFhirStore(Path(settings.data_dir) / "fhir_local.json")
