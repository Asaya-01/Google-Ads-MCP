#!/usr/bin/env bash
#
# Deploy the Creative tab (branch dashboard-creative) WITHOUT touching the
# live dashboard. Run it from a checkout of the dashboard-creative branch:
#
#   git checkout dashboard-creative && git pull origin dashboard-creative && ./dashboard/deploy_creative.sh
#
# What it creates (idempotent, safe to re-run):
#   - image   .../dashboards/asaya-d2c-dashboard:creative   (its own tag; the
#             live service keeps running :latest)
#   - Cloud Run service  asaya-d2c-dashboard-creative  a preview copy of the
#             dashboard with the Creative tab turned on (FEATURES_ON=creative)
#             reading the same page snapshots
#   - Cloud Run job      asaya-d2c-creative   pulls ad-level Meta data into
#             cache/creative/ and builds pages/creative.json
#   - Cloud Scheduler    asaya-d2c-creative   07:34 and 13:34 IST
#
# It never redeploys the live service or the refresh, live, retention or plus
# jobs, and the job never writes cache/meta/ or any page the other tabs read.
#
# Before the first run (once): give the dashboard's service account
# Firestore read/write (Custom Reports) — see docs/creative/phase1.md.

set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="${CONFIG_FILE:-$DIR/deploy.env}"
if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "ERROR: $CONFIG_FILE not found (the same file deploy.sh uses)."
  exit 1
fi
# shellcheck disable=SC1090
source "$CONFIG_FILE"

: "${GOOGLE_PROJECT_ID:?Set GOOGLE_PROJECT_ID in $CONFIG_FILE}"
: "${GOOGLE_OAUTH_CLIENT_ID:?Set GOOGLE_OAUTH_CLIENT_ID in $CONFIG_FILE}"
REGION="${REGION:-asia-south1}"
LIVE_SERVICE="${SERVICE:-asaya-d2c-dashboard}"
CR_SERVICE="${CREATIVE_SERVICE:-asaya-d2c-dashboard-creative}"
CR_JOB="${CREATIVE_JOB:-asaya-d2c-creative}"
AR_REPO="${AR_REPO:-dashboards}"
BUCKET="${GOOGLE_PROJECT_ID}-d2c-dashboard"
SA="d2c-dashboard@${GOOGLE_PROJECT_ID}.iam.gserviceaccount.com"
IMAGE="${REGION}-docker.pkg.dev/${GOOGLE_PROJECT_ID}/${AR_REPO}/${LIVE_SERVICE}:creative"
P=(--project "$GOOGLE_PROJECT_ID" --quiet)

BUILD_SHA="$(git -C "$DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
BUILD_BRANCH="$(git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
if [[ "$BUILD_BRANCH" != "dashboard-creative" ]]; then
  echo "ERROR: this checkout is on '${BUILD_BRANCH}'. Run: git checkout dashboard-creative && git pull origin dashboard-creative"
  exit 1
fi
echo "==> Creative: commit ${BUILD_SHA} on ${BUILD_BRANCH}, project ${GOOGLE_PROJECT_ID}"

echo "==> [1/4] Building the image (tag :creative)"
gcloud builds submit "$DIR" --tag "$IMAGE" "${P[@]}"

ENV_VARS="SNAPSHOT_BUCKET=${BUCKET}@@GOOGLE_OAUTH_CLIENT_ID=${GOOGLE_OAUTH_CLIENT_ID}@@RUNTIME_SA_EMAIL=${SA}"
ENV_VARS="${ENV_VARS}@@BUILD_SHA=${BUILD_SHA}@@BUILD_BRANCH=${BUILD_BRANCH}@@BUILD_AT=$(date -u +%Y-%m-%dT%H:%MZ)"
ENV_VARS="${ENV_VARS}@@FEATURES_ON=creative"
for v in SPEND_SHEET_AFFILIATE SPEND_SHEET_CRM_FLOW SPEND_SHEET_CRM_BROADCAST SPEND_SHEET_REDDIT; do
  [[ -n "${!v:-}" ]] && ENV_VARS="${ENV_VARS}@@${v}=${!v}"
done

echo "==> [2/4] Preview service ${CR_SERVICE} (the live ${LIVE_SERVICE} is not touched)"
gcloud run deploy "$CR_SERVICE" --image "$IMAGE" --region "$REGION" --service-account "$SA" \
  --set-env-vars "^@@^$ENV_VARS" --allow-unauthenticated --memory 1Gi --timeout 900 --max-instances 2 "${P[@]}"

echo "==> [3/4] Job ${CR_JOB}"
gcloud run jobs deploy "$CR_JOB" --image "$IMAGE" --region "$REGION" --service-account "$SA" \
  --set-env-vars "^@@^$ENV_VARS" --command python --args=-m,app.creative.job \
  --memory 2Gi --cpu 1 --task-timeout 3600 --max-retries 0 "${P[@]}"
gcloud run jobs add-iam-policy-binding "$CR_JOB" --region "$REGION" --member "serviceAccount:$SA" \
  --role roles/run.invoker "${P[@]}" >/dev/null

echo "==> [4/4] Schedule (07:34 and 13:34 IST, after the 07:00 refresh's Meta pull)"
RUN_URI="https://run.googleapis.com/v2/projects/${GOOGLE_PROJECT_ID}/locations/${REGION}/jobs/${CR_JOB}:run"
SCHED=(--location "$REGION" --schedule "34 7,13 * * *" --time-zone "Asia/Kolkata" --uri "$RUN_URI"
       --http-method POST --oauth-service-account-email "$SA")
if gcloud scheduler jobs describe "$CR_JOB" --location "$REGION" "${P[@]}" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "$CR_JOB" "${SCHED[@]}" "${P[@]}"
else
  gcloud scheduler jobs create http "$CR_JOB" "${SCHED[@]}" "${P[@]}"
fi

URL="$(gcloud run services describe "$CR_SERVICE" --region "$REGION" --format 'value(status.url)' "${P[@]}")"
cat <<EOM

Done. Creative preview: ${URL}   (open the "Creative" tab)

Next:
  1. On OAuth client ${GOOGLE_OAUTH_CLIENT_ID} add
       Authorized JavaScript origin:  ${URL}
       Authorized redirect URI:       ${URL}/auth/google/redirect
  2. Fill the first weeks now (each run adds about three weeks of history):
       gcloud run jobs execute ${CR_JOB} --region ${REGION} --project ${GOOGLE_PROJECT_ID} --wait
  3. Switch back before the next live deploy:
       git checkout claude/vigilant-edison-bfbypb
EOM
