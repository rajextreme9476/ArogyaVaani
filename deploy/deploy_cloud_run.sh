#!/usr/bin/env bash
# Build & deploy the backend to Cloud Run (Mumbai region, close to users).
#   ./deploy/deploy_cloud_run.sh <PROJECT_ID>
set -euo pipefail
PROJECT_ID="${1:?usage: deploy_cloud_run.sh PROJECT_ID}"
REGION="${REGION:-asia-south1}"
SA_EMAIL="arogyavaani-run@${PROJECT_ID}.iam.gserviceaccount.com"
cd "$(dirname "$0")/../backend"

# Prototype note: calls + hand-offs live in memory, so keep ONE instance (max-instances=1).
# For production move hub state to Firestore / Memorystore and remove that limit.
gcloud run deploy arogyavaani \
  --project "$PROJECT_ID" --region "$REGION" --source . \
  --service-account "$SA_EMAIL" \
  --allow-unauthenticated \
  --timeout 3600 --session-affinity \
  --min-instances 1 --max-instances 1 --cpu 2 --memory 1Gi --concurrency 80 \
  --set-env-vars "GEMINI_MODE=vertex,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1,FHIR_BACKEND=healthcare,FHIR_LOCATION=asia-south1"

URL=$(gcloud run services describe arogyavaani --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')
echo
echo "Backend:        $URL"
echo "Doctor console: $URL/doctor"
echo "Android app → Settings → Server URL: ${URL/https:/wss:}/ws/live"
