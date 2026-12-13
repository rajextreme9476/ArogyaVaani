from app import protocols


def test_preeclampsia_signs_are_high_risk_with_citation():
    a = protocols.assess("anc", {"systolic_bp": 150, "diastolic_bp": 100, "symptoms": ["severe headache"]})
    assert a.risk_level == "high"
    assert a.requires_doctor
    ids = {f.rule_id for f in a.findings}
    assert {"ANC-HTN", "ANC-PE-SYMPTOMS"} <= ids
    assert all(f.source for f in a.findings)


def test_normal_anc_visit_is_low_risk():
    a = protocols.assess("anc", {"systolic_bp": 112, "diastolic_bp": 74, "hemoglobin": 11.5, "symptoms": []})
    assert a.risk_level == "low" and not a.findings and not a.requires_doctor


def test_bleeding_is_emergency():
    a = protocols.assess("anc", {"symptoms": ["vaginal bleeding"]})
    assert a.risk_level == "emergency"
    assert "Call 108 now" in a.next_steps


def test_newborn_fast_breathing_and_child_age_thresholds():
    assert protocols.assess("newborn", {"respiratory_rate": 64}).risk_level == "high"
    assert protocols.assess("child", {"respiratory_rate": 45, "child_age_months": 8}).risk_level == "low"
    assert protocols.assess("child", {"respiratory_rate": 52, "child_age_months": 8}).risk_level == "high"
    assert protocols.assess("child", {"respiratory_rate": 42, "child_age_months": 30}).risk_level == "high"


def test_rules_do_not_leak_across_visit_types():
    # BP 150/100 in a general (non-pregnant) visit is not screened by ANC rules
    assert protocols.assess("general", {"systolic_bp": 150, "diastolic_bp": 100}).risk_level == "low"


def test_strings_and_bad_values_are_tolerated():
    a = protocols.assess("anc", {"systolic_bp": "165", "diastolic_bp": "abc"})
    assert a.risk_level == "high"


def test_output_never_contains_prescription_language():
    a = protocols.assess("anc", {"systolic_bp": 170, "symptoms": ["convulsions"]})
    text = str(a.to_dict()).lower()
    for banned in ("mg", "tablet", "prescribe", "diagnosis:"):
        assert banned not in text


def test_protocol_search_returns_cited_docs():
    hits = protocols.search("immunisation schedule 6 weeks")
    assert hits and hits[0]["id"] == "DOC-IMMUNISATION" and hits[0]["source"]
