#!/usr/bin/env bash
# One-time Google Cloud setup for ArogyaVaani.
# Prereqs: gcloud installed and logged in (gcloud auth login), hackathon credits already
# redeemed on a billing account linked to the project.
#   ./deploy/setup_gcp.sh <PROJECT_ID>
set -euo pipefail
PROJECT_ID="${1:?usage: setup_gcp.sh PROJECT_ID}"
FHIR_LOCATION="${FHIR_LOCATION:-asia-south1}"
DATASET="${FHIR_DATASET:-arogyavaani}"
STORE="${FHIR_STORE:-visits}"
SA="arogyavaani-run"

gcloud config set project "$PROJECT_ID"
echo "Enabling APIs…"
gcloud services enable aiplatform.googleapis.com healthcare.googleapis.com run.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com

echo "Creating FHIR R4 store ${DATASET}/${STORE} in ${FHIR_LOCATION}…"
gcloud healthcare datasets create "$DATASET" --location="$FHIR_LOCATION" 2>/dev/null || echo "  dataset exists"
gcloud healthcare fhir-stores create "$STORE" --dataset="$DATASET" --location="$FHIR_LOCATION" \
  --version=R4 --enable-update-create 2>/dev/null || echo "  FHIR store exists"

echo "Creating service account for Cloud Run…"
gcloud iam service-accounts create "$SA" --display-name="ArogyaVaani Cloud Run" 2>/dev/null || echo "  SA exists"
SA_EMAIL="${SA}@${PROJECT_ID}.iam.gserviceaccount.com"
for ROLE in roles/aiplatform.user roles/healthcare.fhirResourceEditor; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${SA_EMAIL}" \
    --role="$ROLE" --condition=None >/dev/null
done

echo "Local dev credentials (for PyCharm runs)…"
gcloud auth application-default login
gcloud auth application-default set-quota-project "$PROJECT_ID"
echo "Done. Put GOOGLE_CLOUD_PROJECT=${PROJECT_ID} in backend/.env"
