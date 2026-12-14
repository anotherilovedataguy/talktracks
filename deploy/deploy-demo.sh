#!/usr/bin/env bash
# One-command cloud demo: builds the container in Google Cloud and runs it on Cloud Run with built-in sample data.
# Run it from Google Cloud Shell (a terminal in your browser, nothing to install):
#   git clone https://github.com/<you>/talktracks && cd talktracks
#   PROJECT=my-project ./deploy/deploy-demo.sh
# Cost: Cloud Run scales to zero and light use stays inside the free tier. A billing account (card) is still required.
set -euo pipefail
: "${PROJECT:?set PROJECT to your Google Cloud project id}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-talktrack-demo}"
# The demo uses synthetic data only, so a public URL is low risk. Set PUBLIC=0 to require Google sign-in instead.
PUBLIC="${PUBLIC:-1}"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com --project "$PROJECT"

AUTH_FLAG="--no-allow-unauthenticated"
[ "$PUBLIC" = "1" ] && AUTH_FLAG="--allow-unauthenticated"

gcloud run deploy "$SERVICE" --source . --project "$PROJECT" --region "$REGION" \
  --set-env-vars "DATA_SOURCE=synthetic,WRITER=template" \
  --min-instances 0 --max-instances 2 --memory 512Mi --timeout 60 $AUTH_FLAG

URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" --format 'value(status.url)')"
echo
echo "Live at: $URL"
[ "$PUBLIC" = "1" ] || echo "Private. Open it with: gcloud run services proxy $SERVICE --project $PROJECT --region $REGION"
echo "Stop it any time: gcloud run services delete $SERVICE --project $PROJECT --region $REGION"
