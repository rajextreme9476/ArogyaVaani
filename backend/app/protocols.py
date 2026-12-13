"""Deterministic, protocol-grounded danger-sign screening.

The LLM never decides risk on its own: it extracts vitals/symptoms, and this
module applies rules from knowledge/protocols.json. Every finding carries the
protocol source so the agent can cite it, and the output never contains a
diagnosis or a prescription.
"""
from __future__ import annotations

import json
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KB_PATH = Path(__file__).resolve().parent / "knowledge" / "protocols.json"
RISK_ORDER = {"none": 0, "low": 1, "moderate": 2, "high": 3, "emergency": 4}
VISIT_TYPES = ("anc", "postnatal", "newborn", "child", "general")
_OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt, "==": operator.eq}

NUMERIC_FIELDS = (
    "systolic_bp",
    "diastolic_bp",
    "temperature_c",
    "pulse",
    "respiratory_rate",
    "spo2",
    "weight_kg",
    "hemoglobin",
    "gestational_age_weeks",
    "child_age_months",
)


@dataclass
class Finding:
    rule_id: str
    label: str
    risk: str
    source: str
    guidance: str


@dataclass
class Assessment:
    risk_level: str = "low"
    findings: list[Finding] = field(default_factory=list)
    requires_doctor: bool = False
    next_steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_level": self.risk_level,
            "requires_doctor_handoff": self.requires_doctor,
            "danger_signs": [f.__dict__ for f in self.findings],
            "next_steps": self.next_steps,
            "safety_note": (
                "This is a screening result from government protocols, not a diagnosis. "
                "Do not name a disease or suggest any medicine. "
                + ("A doctor must review this case now." if self.requires_doctor else "")
            ).strip(),
        }


def load_kb(path: Path = KB_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


_KB = load_kb()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def _symptom_match(symptoms: list[str], keywords: list[str]) -> bool:
    joined = " | ".join(_norm(s) for s in symptoms)
    return any(re.search(rf"\b{re.escape(_norm(k))}\b", joined) for k in keywords)


def _child_fast_breathing(vals: dict[str, float]) -> bool:
    rr, age = vals.get("respiratory_rate"), vals.get("child_age_months")
    if rr is None or age is None:
        return False
    if 2 <= age < 12:
        return rr >= 50
    if 12 <= age <= 60:
        return rr >= 40
    return False


def _cond_ok(cond: dict[str, Any], vals: dict[str, float]) -> bool:
    v = vals.get(cond["field"])
    return v is not None and _OPS[cond["op"]](v, cond["value"])


def _rule_matches(check: dict[str, Any], vals: dict[str, float], symptoms: list[str]) -> bool:
    if "any" in check and any(_cond_ok(c, vals) for c in check["any"]):
        return True
    if "all" in check and all(_cond_ok(c, vals) for c in check["all"]):
        return True
    if "symptoms_any" in check and _symptom_match(symptoms, check["symptoms_any"]):
        return True
    if check.get("child_fast_breathing") and _child_fast_breathing(vals):
        return True
    return False


def coerce_numbers(data: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for key in NUMERIC_FIELDS:
        raw = data.get(key)
        if raw in (None, ""):
            continue
        try:
            out[key] = float(raw)
        except (TypeError, ValueError):
            continue
    return out


def assess(visit_type: str, data: dict[str, Any]) -> Assessment:
    visit_type = (visit_type or "general").lower()
    if visit_type not in VISIT_TYPES:
        visit_type = "general"
    vals = coerce_numbers(data)
    symptoms = [s for s in (data.get("symptoms") or []) if isinstance(s, str)]

    result = Assessment()
    for rule in _KB["rules"]:
        if visit_type not in rule["visit_types"]:
            continue
        if _rule_matches(rule["check"], vals, symptoms):
            result.findings.append(
                Finding(rule["id"], rule["label"], rule["risk"], rule["source"], rule["guidance"])
            )

    if result.findings:
        result.risk_level = max((f.risk for f in result.findings), key=RISK_ORDER.__getitem__)
    result.requires_doctor = RISK_ORDER[result.risk_level] >= RISK_ORDER["high"]
    if result.risk_level == "emergency":
        result.next_steps = ["Call 108 now", "Connect to the on-duty doctor", "Book emergency referral"]
    elif result.requires_doctor:
        result.next_steps = ["Connect to the on-duty doctor", "Book a same-day PHC slot", "Raise a referral"]
    elif result.risk_level == "moderate":
        result.next_steps = ["Book a PHC/ANM review within the week", "Schedule a follow-up call"]
    else:
        result.next_steps = ["Schedule the next routine visit"]
    return result


def search(query: str, limit: int = 3) -> list[dict[str, str]]:
    """Tiny keyword retriever over rules + documents (swap for Vertex AI Search in production)."""
    q = set(_norm(query).split())
    if not q:
        return []
    scored = []
    for doc in _KB["documents"]:
        words = set(_norm(doc["title"] + " " + doc["text"]).split())
        scored.append((len(q & words), {"id": doc["id"], "title": doc["title"], "text": doc["text"], "source": doc["source"]}))
    for rule in _KB["rules"]:
        words = set(_norm(rule["label"] + " " + rule["guidance"]).split())
        scored.append(
            (len(q & words), {"id": rule["id"], "title": rule["label"], "text": rule["guidance"], "source": rule["source"]})
        )
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for score, item in scored[:limit] if score > 0]
