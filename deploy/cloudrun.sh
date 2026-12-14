#!/usr/bin/env bash
# Deploys the web app to Cloud Run and creates a weekly batch job + scheduler trigger.
# Usage: PROJECT=my-proj REGION=us-central1 ./deploy/cloudrun.sh
# Needs: gcloud authenticated, billing on. Review before running: it creates real resources.
set -euo pipefail
: "${PROJECT:?set PROJECT}"; REGION="${REGION:-us-central1}"; REPO="${REPO:-talktrack}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$REPO/talktrack:$(git rev-parse --short HEAD 2>/dev/null || date +%s)"
ENV_VARS="DATA_SOURCE=${DATA_SOURCE:-bigquery},WRITER=${WRITER:-template},GCP_PROJECT=$PROJECT,GCP_LOCATION=${GCP_LOCATION:-global},GEMINI_MODEL=${GEMINI_MODEL:-gemini-3.8-flash},BQ_TABLE=${BQ_TABLE:-},BQ_NOTES_TABLE=${BQ_NOTES_TABLE:-}"

gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  cloudscheduler.googleapis.com aiplatform.googleapis.com bigquery.googleapis.com --project "$PROJECT"
gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" --project "$PROJECT"
gcloud builds submit --tag "$IMAGE" --project "$PROJECT" .

# Service account with only what the app needs
SA="talktrack@$PROJECT.iam.gserviceaccount.com"
gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud iam service-accounts create talktrack --project "$PROJECT"
for role in roles/bigquery.dataViewer roles/bigquery.jobUser roles/aiplatform.user; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$role" --condition=None >/dev/null
done

# Web app: authenticated access only. Add --allow-unauthenticated only if you accept a public dashboard.
gcloud run deploy talktrack --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" --set-env-vars "$ENV_VARS" --no-allow-unauthenticated \
  --min-instances 0 --max-instances 3 --memory 512Mi

# Weekly batch job: same image, different command. Writes the report to the job's output bucket if you add one.
gcloud run jobs deploy talktrack-weekly --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" --set-env-vars "$ENV_VARS" --command talktrack --args run
gcloud scheduler jobs create http talktrack-weekly --location "$REGION" --project "$PROJECT" \
  --schedule "0 6 * * 1" --time-zone "America/Chicago" --http-method POST \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/talktrack-weekly:run" \
  --oauth-service-account-email "$SA" 2>/dev/null || echo "scheduler job exists; update it manually if the schedule changed"
echo "Deployed. Kill switch: gcloud run services update talktrack --update-env-vars KILL_SWITCH=1 --region $REGION"
