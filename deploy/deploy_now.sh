#!/usr/bin/env bash
# ArogyaVaani: one-shot Google Cloud setup + Cloud Run deploy (run inside Cloud Shell).
set -uo pipefail
P=rjtest-674d3
REGION=asia-south1
SA=arogyavaani-run
SA_EMAIL="${SA}@${P}.iam.gserviceaccount.com"
LOG=~/deploy_log.txt
exec > >(tee "$LOG") 2>&1

cd ~ && rm -rf ArogyaVaani && tar xzf ArogyaVaani.tgz && echo "[1] code extracted"
gcloud config set project "$P" --quiet

gcloud healthcare datasets create arogyavaani --location="$REGION" --quiet 2>&1 | tail -1
gcloud healthcare fhir-stores create visits --dataset=arogyavaani --location="$REGION" \
  --version=R4 --enable-update-create --quiet 2>&1 | tail -1
echo "[2] FHIR store ready"

gcloud iam service-accounts create "$SA" --display-name="ArogyaVaani Cloud Run" --quiet 2>&1 | tail -1
for ROLE in roles/aiplatform.user roles/healthcare.fhirResourceEditor; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:${SA_EMAIL}" \
    --role="$ROLE" --condition=None --quiet >/dev/null && echo "    bound $ROLE"
done
echo "[3] service account ready"

cd ~/ArogyaVaani/backend
# Cost-friendly: scale to zero when idle (min 0), 1 instance max (prototype keeps call state in memory).
gcloud run deploy arogyavaani --source . --region "$REGION" --project "$P" \
  --service-account "$SA_EMAIL" --allow-unauthenticated \
  --timeout 3600 --session-affinity --min-instances 0 --max-instances 1 \
  --cpu 1 --memory 1Gi --concurrency 80 --quiet \
  --set-env-vars "GEMINI_MODE=vertex,GOOGLE_CLOUD_PROJECT=${P},GOOGLE_CLOUD_LOCATION=us-central1,FHIR_BACKEND=healthcare,FHIR_LOCATION=${REGION},FHIR_DATASET=arogyavaani,FHIR_STORE=visits"

URL=$(gcloud run services describe arogyavaani --region "$REGION" --project "$P" --format='value(status.url)')
echo "[4] deployed: $URL"
echo "HEALTH: $(curl -s "$URL/api/health")"
echo "ASSESS: $(curl -s -X POST "$URL/api/assess" -H 'Content-Type: application/json' -d '{"visit_type":"anc","data":{"systolic_bp":150,"diastolic_bp":100}}' | head -c 120)"

# Check the Live model is reachable on Vertex AI with the service's settings
cd ~/ArogyaVaani/backend && pip install -q --user google-genai >/dev/null 2>&1
python3 - <<'PY'
import asyncio, os
from google import genai
from google.genai import types
c = genai.Client(vertexai=True, project="rjtest-674d3", location="us-central1")
async def main():
    for m in ["gemini-live-2.5-flash-native-audio", "gemini-live-2.5-flash-preview-native-audio-09-2025", "gemini-2.0-flash-live-preview-04-09"]:
        try:
            async with c.aio.live.connect(model=m, config=types.LiveConnectConfig(response_modalities=["AUDIO"])) as s:
                print("LIVE_MODEL_OK", m); return
        except Exception as e:
            print("LIVE_MODEL_FAIL", m, str(e)[:120])
asyncio.run(main())
PY
echo "DOCTOR CONSOLE: $URL/doctor"
echo "APP SERVER URL: ${URL/https:/wss:}/ws/live"
echo "ALL_DONE"
