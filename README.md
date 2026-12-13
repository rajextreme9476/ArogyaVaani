# ArogyaVaani — prototype (Build with Google Gemini · PS 03)

A voice co-pilot for ASHA workers that works in their own language and takes action. The worker talks naturally (Hindi, Marathi, Tamil, code-mixed…).
**Gemini Live** understands the speech. A **protocol engine** screens for danger signs and cites the government guideline.
The visit is saved as a **FHIR R4** record, and high-risk cases are **warm-handed to a doctor**.

```
ArogyaVaani/
├── backend/        ← open in PyCharm (FastAPI + Gemini Live API + FHIR + doctor console)
├── android/        ← open in Android Studio (Kotlin + Jetpack Compose app)
└── deploy/         ← Google Cloud setup + Cloud Run deploy scripts
```

## How it answers the judges' feedback

| Judges asked for | Where it is in the prototype |
|---|---|
| **Low-bandwidth voice** | Phone ↔ server link has 2 codecs: HD (16 kHz PCM, ~256 kbps) and **Low-bandwidth (8 kHz G.711 µ-law, 64 kbps, same as a phone call)**. *Auto* mode picks one from the network. Live ↑/↓ kbps shown in the app. Dropped connections **resume the same Gemini session** (session-resumption handle), so the conversation isn't lost. `backend/scripts/stream_wav.py --codec mulaw8k --jitter-ms 150` reproduces a bad network. |
| **Noisy-clinic performance** | Android `VOICE_COMMUNICATION` mic with hardware **NoiseSuppressor + AcousticEchoCanceler + AGC**. Server **"noisy-clinic" VAD profile** (low start-of-speech sensitivity, 900 ms silence window) so fans, traffic and chatter don't trigger turns. Barge-in flushes playback instantly. Text fallback box. `stream_wav.py --snr 0` mixes babble, fan and horn noise at any SNR and reports transcripts and latency. |
| **Regional dialects** | 11 Indian languages in the app. The prompt mirrors the worker's dialect and code-switching and understands local number/unit forms ("sava sau", "8 mahina", °F fever). `backend/scripts/dialect_eval.py` benchmarks Hindi, Hinglish, Marathi, Bhojpuri, Tamil, Kannada, Bengali, Gujarati-mix, Telugu and Awadhi, and writes a results table. |
| **Live FHIR record creation** | `create_visit_record` writes a FHIR R4 **transaction Bundle** (Patient + Encounter + LOINC-coded vitals Observations + RiskAssessment). Appointment, ServiceRequest (referral) and CommunicationRequest (follow-up call) are also created. It goes to the **Cloud Healthcare API FHIR store** (`FHIR_BACKEND=healthcare`) or a local store. The app shows the record card, and the doctor console lists records live. |
| **Warm doctor hand-offs** | High or emergency risk **automatically** alerts the doctor console (`/doctor`) with an SBAR summary and the live transcript. This is a server-side rule, so it never depends on the LLM. The doctor accepts, and their typed instructions are **spoken to the ASHA in her language** by the agent. The wait time is shown to the worker. |
| **Strict non-diagnostic safety** | Risk is decided by rules in `app/knowledge/protocols.json` (MoHFW ANC / HBNC / IMNCI danger signs), never by the model. Every finding carries its source. The prompt forbids diagnosis and prescriptions. Tests check that tool output never contains medicine/dose language. |

## 1 · Run the backend in PyCharm (10 min)

1. PyCharm → **Open** `ArogyaVaani/backend`.
2. Settings → Python Interpreter → **Add → Virtualenv** (Python 3.11+), then in the terminal:
   `pip install -r requirements-dev.txt`
3. `cp .env.example .env`. To try it without Google Cloud first, set `GEMINI_MODE=fake`.
4. Right-click `run.py` → **Run**. Open http://localhost:8080/doctor
5. Tests: right-click `tests` → **Run pytest** (14 tests).

**Real Gemini (Vertex AI, uses your credits):** run `deploy/setup_gcp.sh <PROJECT_ID>` once.
Then set `GEMINI_MODE=vertex` and `GOOGLE_CLOUD_PROJECT=<PROJECT_ID>` in `.env`.
To write records to the Healthcare API, also set `FHIR_BACKEND=healthcare`.
If Vertex says the Live model isn't found, check the current native-audio Live model name for `us-central1` in the Vertex AI Live API docs and set `LIVE_MODEL`.

## 2 · Run the app in Android Studio

1. Android Studio → **Open** `ArogyaVaani/android` and let Gradle sync (install SDK 35 if asked).
2. **Emulator:** the default server URL `ws://10.0.2.2:8080/ws/live` reaches your laptop's backend.
   **Real phone (best for the demo):** phone and laptop on the same Wi-Fi. In the app ⚙ Settings, set the server to `ws://<laptop-Wi-Fi-IP>:8080/ws/live` (macOS: `ipconfig getifaddr en0`), or use the Cloud Run `wss://…/ws/live` URL.
3. ▶ Run, grant the microphone permission, pick a language, tap the mic and talk.

## 3 · Deploy to Google Cloud

```bash
./deploy/setup_gcp.sh <PROJECT_ID>        # APIs, FHIR store (asia-south1), service account, local ADC
./deploy/deploy_cloud_run.sh <PROJECT_ID> # Cloud Run in Mumbai; prints the doctor-console + app URLs
```

## Demo script (≈3 min, for the video)

1. Laptop: open `/doctor`. Phone: app in **Low-bandwidth** mode with **Noisy-clinic** on, and a TV or YouTube "market noise" playing in the background.
2. Say in Hindi/Marathi: *"Sunita Pawar, 24 saal, aath mahine, BP ek sau pachaas by sau, sir mein dard aur chehre pe soojan hai."*
3. Show the red **HIGH RISK** banner with MoHFW citations. Confirm the read-back → **FHIR record created**, PHC slot booked, referral raised.
4. The doctor console beeps. **Accept**, type "Send her to PHC now, check urine albumin" → the agent speaks it to the ASHA in her language.
5. Turn on airplane mode for 3 s, then off → the app reconnects and the conversation continues.
6. Show `dialect_eval_results.md` and a `stream_wav.py --snr 0 --codec mulaw8k` run as evidence.

## Prototype limits (say this honestly to judges)
- Call and hand-off state is in memory, so Cloud Run runs as 1 instance. Production would use Firestore/Memorystore.
- Danger-sign thresholds summarise public MoHFW/IMNCI guidance and need clinician review before field use.
- The doctor "joins" by typed instructions that the agent relays by voice. A full 3-way audio bridge (SIP/WebRTC) is the next step.
