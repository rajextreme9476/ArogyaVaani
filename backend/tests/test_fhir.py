import asyncio
from pathlib import Path

from app import protocols
from app.fhir import LocalFhirStore, build_visit_bundle

VISIT = {"patient_name": "Sunita Pawar", "age_years": 24, "sex": "female", "visit_type": "anc",
         "gestational_age_weeks": 32, "systolic_bp": 150, "diastolic_bp": 100,
         "symptoms": ["severe headache"], "abha_id": "12-3456-7890-1234"}


def test_bundle_has_coded_resources():
    a = protocols.assess("anc", VISIT)
    b = build_visit_bundle(VISIT, a, "asha-001")
    types_ = [e["resource"]["resourceType"] for e in b["entry"]]
    assert b["type"] == "transaction"
    assert types_[:2] == ["Patient", "Encounter"] and "RiskAssessment" in types_
    bp = next(e["resource"] for e in b["entry"] if e["resource"].get("code", {}).get("coding", [{}])[0].get("code") == "85354-9")
    assert {c["code"]["coding"][0]["code"] for c in bp["component"]} == {"8480-6", "8462-4"}
    patient = b["entry"][0]["resource"]
    assert patient["gender"] == "female" and patient["identifier"][0]["value"].startswith("12-")


def test_local_store_resolves_references(tmp_path: Path):
    store = LocalFhirStore(tmp_path / "f.json")
    b = build_visit_bundle(VISIT, protocols.assess("anc", VISIT), "asha-001")
    refs = asyncio.run(store.transaction(b))
    patient_ref = refs[0]
    enc = asyncio.run(store.read(refs[1]))
    assert enc["subject"]["reference"] == patient_ref
    assert "urn:uuid" not in str(store.resources)
    assert (tmp_path / "f.json").exists()
