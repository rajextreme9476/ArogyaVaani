"""ArogyaVaani live API test suite – run in Cloud Shell:  python3 api_test.py"""
import asyncio, json, time, urllib.request
import websockets

BASE = "https://arogyavaani-605264664095.asia-south1.run.app"
WSS = BASE.replace("https://", "wss://")
results = []

def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name:42s} {detail}")

def http(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read().decode()
        return r.status, data, int((time.time() - t) * 1000)

# ---------- REST ----------
try:
    st, body, ms = http("GET", "/api/health")
    j = json.loads(body)
    check("GET /api/health", st == 200 and j["status"] == "ok",
          f"{ms} ms · model={j['live_model']} · fhir={j['fhir_backend']} · mode={j['gemini_mode']}")
except Exception as e:
    check("GET /api/health", False, str(e))

CASES = [
    ("ANC BP 150/100 + headache", "anc", {"systolic_bp": 150, "diastolic_bp": 100, "symptoms": ["severe headache"]}, "high"),
    ("ANC normal visit", "anc", {"systolic_bp": 112, "diastolic_bp": 72, "hemoglobin": 11.5}, "low"),
    ("ANC bleeding", "anc", {"symptoms": ["vaginal bleeding"]}, "emergency"),
    ("Newborn breathing 66/min", "newborn", {"respiratory_rate": 66}, "high"),
    ("Child 8 mo breathing 45/min", "child", {"respiratory_rate": 45, "child_age_months": 8}, "low"),
    ("Moderate anaemia Hb 8.5", "anc", {"hemoglobin": 8.5}, "moderate"),
]
for name, vt, data, want in CASES:
    try:
        st, body, ms = http("POST", "/api/assess", {"visit_type": vt, "data": data})
        j = json.loads(body)
        check(f"POST /api/assess – {name}", j["risk_level"] == want, f"{ms} ms · got {j['risk_level']} (want {want})")
    except Exception as e:
        check(f"POST /api/assess – {name}", False, str(e))

try:
    st, body, ms = http("GET", "/doctor")
    check("GET /doctor (console page)", st == 200 and "Doctor Console" in body, f"{ms} ms · {len(body)} bytes")
except Exception as e:
    check("GET /doctor (console page)", False, str(e))

try:
    st, body, ms = http("GET", "/api/records?limit=20")
    recs = json.loads(body)
    kinds = sorted({r["resourceType"] for r in recs})
    check("GET /api/records (Healthcare FHIR store)", st == 200 and len(recs) > 0, f"{ms} ms · {len(recs)} records · {kinds}")
    if recs:
        ref = f"{recs[0]['resourceType']}/{recs[0]['id']}"
        st, body, ms = http("GET", f"/api/fhir/{ref}")
        check("GET /api/fhir/{type}/{id}", st == 200 and json.loads(body)["id"] == recs[0]["id"], f"{ms} ms · {ref}")
except Exception as e:
    check("GET /api/records (Healthcare FHIR store)", False, str(e))

# ---------- WebSocket: live voice agent + doctor ----------
async def live_call():
    seen = {"ready": False, "agent_text": "", "audio": 0, "risk": None, "fhir": [], "actions": [],
            "handoff_waiting": False, "handoff_accepted": False, "doctor_relay": False, "latency": None}
    async def doctor():
        async with websockets.connect(WSS + "/ws/doctor", open_timeout=30) as d:
            end = time.time() + 70
            done = False
            while time.time() < end:
                try:
                    ev = json.loads(await asyncio.wait_for(d.recv(), timeout=3))
                except asyncio.TimeoutError:
                    continue
                if ev.get("type") == "handoff" and ev.get("handoff", {}).get("status") == "waiting" and not done:
                    seen["handoff_waiting"] = True
                    hid = ev["handoff"]["handoff_id"]
                    await d.send(json.dumps({"type": "accept", "handoff_id": hid, "doctor": "Dr. Mehta"}))
                    await asyncio.sleep(1.5)
                    await d.send(json.dumps({"type": "message", "handoff_id": hid, "text": "Send her to PHC now."}))
                    done = True
    async def phone():
        async with websockets.connect(WSS + "/ws/live", max_size=None, open_timeout=30) as ws:
            await ws.send(json.dumps({"type": "start", "language": "hi-IN", "codec": "mulaw8k",
                                      "worker_id": "API-TEST", "noisy_mode": True}))
            t0 = time.time(); asked = False
            while time.time() - t0 < 65:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=3)
                except asyncio.TimeoutError:
                    await ws.send(b"\xff" * 800); continue
                if isinstance(msg, bytes):
                    seen["audio"] += len(msg); continue
                ev = json.loads(msg); t = ev.get("type")
                if t == "ready" and not asked:
                    seen["ready"] = True; asked = True
                    await ws.send(json.dumps({"type": "text", "text":
                        "Sunita Pawar, 24 saal, aath mahine. BP ek sau pachaas by sau, sir mein dard aur chehre pe soojan."}))
                elif t == "transcript" and ev.get("role") == "agent":
                    seen["agent_text"] += ev["text"]
                elif t == "risk":
                    seen["risk"] = ev["risk_level"]
                elif t == "fhir":
                    seen["fhir"] = ev["resources"]
                elif t == "action":
                    seen["actions"].append(f"{ev['name']}:{ev['result'].get('status', ev['result'].get('risk_level', 'err' if 'error' in ev['result'] else 'ok'))}")
                elif t == "handoff" and ev.get("status") == "accepted":
                    seen["handoff_accepted"] = True
                elif t == "doctor_message":
                    seen["doctor_relay"] = True
                elif t == "latency" and seen["latency"] is None:
                    seen["latency"] = ev["ms"]
            await ws.send(json.dumps({"type": "end"}))
    await asyncio.gather(doctor(), phone())
    return seen

try:
    s = asyncio.run(live_call())
    check("WS /ws/live connects to Gemini Live", s["ready"])
    check("Agent replies (Hindi text)", len(s["agent_text"]) > 10, s["agent_text"][:70].replace("\n", " "))
    check("Agent replies (spoken audio)", s["audio"] > 8000, f"{s['audio']} bytes ≈ {s['audio']/8000:.1f}s @ 8 kHz µ-law")
    check("Protocol screening via tool call", s["risk"] == "high", f"risk={s['risk']}")
    check("FHIR record auto-saved (Healthcare API)", any(r.startswith("Patient/") for r in s["fhir"]), f"{len(s['fhir'])} resources")
    check("Doctor console gets hand-off", s["handoff_waiting"])
    check("Hand-off accepted → app notified", s["handoff_accepted"])
    check("Doctor instruction relayed to app", s["doctor_relay"])
    print("      actions:", ", ".join(s["actions"]))
except Exception as e:
    check("WS live call", False, repr(e))

ok = sum(1 for _, p in results if p)
print(f"\n==== {ok}/{len(results)} checks passed ====")
