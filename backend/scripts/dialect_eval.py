"""Regional-dialect extraction benchmark.

Sends field-style utterances in several Indian languages / code-mixed dialects to Gemini with the
same tool schema the live agent uses, and checks that it calls assess_danger_signs with the right
visit type and vitals, and that the protocol engine then gives the expected risk level.

  python scripts/dialect_eval.py                 # uses settings from .env (vertex or studio)
  python scripts/dialect_eval.py --out results.md

Add your own recorded transcripts to CASES – ideally from real ASHA role-plays.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from google.genai import types  # noqa: E402

from app import protocols  # noqa: E402
from app.config import settings  # noqa: E402
from app.live import make_client  # noqa: E402
from app.prompts import system_instruction  # noqa: E402
from app.tools import FUNCTION_DECLARATIONS  # noqa: E402

CASES = [
    {"lang": "Hindi", "text": "Sunita ji aath mahine ki pregnant hain, BP ek sau pachaas by sau hai, sir mein bahut dard hai.",
     "visit_type": "anc", "expect": {"systolic_bp": 150, "diastolic_bp": 100}, "risk": "high"},
    {"lang": "Hinglish", "text": "Madam, patient 32 weeks pregnant hai, BP 118 by 76, Hb 11 point 2, sab normal lag raha hai.",
     "visit_type": "anc", "expect": {"systolic_bp": 118, "diastolic_bp": 76}, "risk": "low"},
    {"lang": "Marathi", "text": "ताईंना सातवा महिना चालू आहे, बीपी एकशे साठ बाय एकशे दहा आहे आणि चेहऱ्यावर सूज आहे.",
     "visit_type": "anc", "expect": {"systolic_bp": 160, "diastolic_bp": 110}, "risk": "high"},
    {"lang": "Bhojpuri", "text": "बच्चा दस दिन के बा, एक मिनट में पैंसठ बार सांस लेत बा, दूध नइखे पियत.",
     "visit_type": "newborn", "expect": {"respiratory_rate": 65}, "risk": "emergency"},
    {"lang": "Tamil", "text": "குழந்தைக்கு பத்து மாதம், நிமிடத்துக்கு ஐம்பத்தைந்து முறை மூச்சு விடுகிறது, இருமல் இருக்கு.",
     "visit_type": "child", "expect": {"respiratory_rate": 55}, "risk": "high"},
    {"lang": "Kannada", "text": "ಗರ್ಭಿಣಿಗೆ ಎಂಟನೇ ತಿಂಗಳು, ಹಿಮೋಗ್ಲೋಬಿನ್ ಆರು ಪಾಯಿಂಟ್ ಐದು ಇದೆ, ತುಂಬಾ ಸುಸ್ತು.",
     "visit_type": "anc", "expect": {"hemoglobin": 6.5}, "risk": "high"},
    {"lang": "Bengali", "text": "নবজাতকের বয়স পাঁচ দিন, গায়ের তাপমাত্রা আটত্রিশ ডিগ্রি, হাতের তালু হলুদ।",
     "visit_type": "newborn", "expect": {"temperature_c": 38}, "risk": "high"},
    {"lang": "Gujarati-Hindi mix", "text": "બેનને નવમો મહિનો છે, bleeding ચાલુ છે, ખૂબ દુખાવો છે.",
     "visit_type": "anc", "expect": {}, "risk": "emergency"},
    {"lang": "Telugu", "text": "గర్భిణీకి ఏడో నెల, బిపి నూట నలభై ఐదు బై తొంభై ఐదు, తలనొప్పి ఉంది.",
     "visit_type": "anc", "expect": {"systolic_bp": 145, "diastolic_bp": 95}, "risk": "high"},
    {"lang": "Awadhi/Hindi (°F)", "text": "Bitiya do saal ki hai, 103 bukhar hai, saans theek chal rahi hai, 30 minute mein.",
     "visit_type": "child", "expect": {"temperature_c": 39.4}, "risk": None},
]


def close(a, b, tol=0.6) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dialect_eval_results.md")
    args = ap.parse_args()
    client = make_client()
    cfg = types.GenerateContentConfig(
        system_instruction=system_instruction("hi-IN", "eval"),
        tools=[types.Tool(function_declarations=[d for d in FUNCTION_DECLARATIONS if d.name == "assess_danger_signs"])],
        tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),
        temperature=0,
    )
    rows, passed = [], 0
    for case in CASES:
        t0 = time.time()
        resp = client.models.generate_content(model=settings.text_model, contents=case["text"], config=cfg)
        ms = int((time.time() - t0) * 1000)
        calls = resp.function_calls or []
        fargs = dict(calls[0].args) if calls else {}
        vt_ok = fargs.get("visit_type") == case["visit_type"]
        vals_ok = all(close(fargs.get(k), v) for k, v in case["expect"].items())
        risk = protocols.assess(fargs.get("visit_type", "general"), fargs).risk_level if calls else "-"
        risk_ok = case["risk"] is None or risk == case["risk"]
        ok = vt_ok and vals_ok and risk_ok
        passed += ok
        rows.append(f"| {case['lang']} | {'✅' if ok else '❌'} | {fargs.get('visit_type')} | "
                    f"{ {k: fargs.get(k) for k in case['expect']} } | {risk} (exp {case['risk']}) | {ms} |")
        print(rows[-1])
    table = ("| Language / dialect | Pass | Visit type | Extracted vitals | Risk | ms |\n|---|---|---|---|---|---|\n"
             + "\n".join(rows) + f"\n\n**{passed}/{len(CASES)} passed** with model `{settings.text_model}`.\n")
    Path(args.out).write_text(table, encoding="utf-8")
    print(f"\n{passed}/{len(CASES)} passed → {args.out}")


if __name__ == "__main__":
    main()
