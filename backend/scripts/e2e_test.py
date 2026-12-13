"""End-to-end check of the deployed ArogyaVaani backend with real Gemini Live.
Simulates the ASHA app (text input) + the doctor console (accept + instruction)."""
import asyncio, json, sys, time
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "wss://arogyavaani-7yjkcolxxa-el.a.run.app"
UTT = ("Sunita Pawar, 24 saal, aath mahine ki pregnant hai. BP ek sau pachaas by sau hai, "
       "sir mein bahut dard aur chehre pe soojan hai.")

async def doctor(events):
    async with websockets.connect(BASE + "/ws/doctor") as d:
        accepted = False
        t_end = time.time() + 80
        while time.time() < t_end:
            try:
                ev = json.loads(await asyncio.wait_for(d.recv(), timeout=5))
            except asyncio.TimeoutError:
                continue
            if ev.get("type") == "handoff" and ev.get("handoff", {}).get("status") == "waiting" and not accepted:
                hid = ev["handoff"]["handoff_id"]
                print(f"[doctor] hand-off received: {ev['handoff']['reason'][:90]}")
                await asyncio.sleep(2)
                await d.send(json.dumps({"type": "accept", "handoff_id": hid, "doctor": "Dr. Mehta"}))
                await asyncio.sleep(2)
                await d.send(json.dumps({"type": "message", "handoff_id": hid,
                                         "text": "Send her to PHC now, check urine albumin. I will see her at 3:30."}))
                print("[doctor] accepted + instruction sent")
                accepted = True
                events.append("doctor_done")

async def phone(events):
    async with websockets.connect(BASE + "/ws/live", max_size=None) as ws:
        await ws.send(json.dumps({"type": "start", "language": "hi-IN", "codec": "mulaw8k",
                                  "worker_id": "ASHA-E2E-TEST", "noisy_mode": True}))
        audio_bytes = 0
        t0 = time.time()
        sent = False
        confirmed = False
        while time.time() - t0 < 75:
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=4)
            except asyncio.TimeoutError:
                # keep the line alive with 100 ms of mu-law silence
                await ws.send(b"\xff" * 800)
                continue
            if isinstance(msg, bytes):
                audio_bytes += len(msg)
                continue
            ev = json.loads(msg)
            t = ev.get("type")
            if t == "ready":
                print(f"[phone] READY model={ev.get('model')} codec={ev.get('codec')}")
                await ws.send(json.dumps({"type": "text", "text": UTT}))
                print(f"[phone] ASHA says: {UTT}")
                sent = True
            elif t == "transcript" and ev.get("role") == "agent":
                print(ev["text"], end="", flush=True)
            elif t == "turn_complete":
                print("  <turn>")
                if not confirmed and sent:
                    confirmed = True
                    await ws.send(json.dumps({"type": "text", "text": "Haan, sahi hai. Record save karo aur aaj PHC slot book karo."}))
                    print("[phone] ASHA says: Haan, sahi hai. Record save karo aur aaj PHC slot book karo.")
            elif t == "risk":
                print(f"\n[RISK] {ev['risk_level']} :: " + "; ".join(d['label'] for d in ev['danger_signs']))
            elif t == "fhir":
                print(f"\n[FHIR] {ev['resources']}")
            elif t == "action":
                print(f"\n[ACTION] {ev['name']} -> {json.dumps(ev['result'])[:140]}")
            elif t == "handoff":
                print(f"\n[HANDOFF] {ev}")
            elif t == "doctor_message":
                print(f"\n[DOCTOR MSG] {ev['text']}")
            elif t == "latency":
                print(f"\n[latency] {ev['ms']} ms")
            elif t == "error":
                print(f"\n[ERROR] {ev}")
            elif t == "bandwidth":
                pass
            if "doctor_done" in events and t == "turn_complete" and time.time() - t0 > 40:
                pass
        print(f"\n[phone] agent audio received: {audio_bytes} bytes (~{audio_bytes/8000:.1f}s at 8 kHz)")

async def main():
    events = []
    await asyncio.gather(doctor(events), phone(events))

asyncio.run(main())
