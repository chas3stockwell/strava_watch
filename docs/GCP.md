# GCP deployment

The live projection service runs as CPU Cloud Run instances in three regions, matching `src/strava_watch/routing.py`:

| routing.py        | GCP region        |
|-------------------|-------------------|
| `us-east-1`       | `us-east1`        |
| `eu-central-1`    | `europe-west3`    |
| `ap-northeast-1`  | `asia-northeast1` |

Each region has a Memorystore for Redis instance (10-second projection TTL). Cloud Run reaches Redis over Direct VPC Egress; Serverless VPC Access connectors are also provisioned. A Global External Application Load Balancer fronts the three Cloud Run services and fails over across regions when a backend is unavailable (Scenario C).

## Prerequisites

- A GCP project with billing enabled
- `gcloud` and Terraform >= 1.6
- No long-lived JSON keys: GitHub Actions uses Workload Identity Federation

## First-time apply

```bash
gcloud auth login
gcloud config set project YOUR_PROJECT
cd infra/gcp
cp terraform.tfvars.example terraform.tfvars   # edit project_id and image
terraform init
terraform apply
```

Build and push the image to Artifact Registry:

```bash
REGION=us-east1
PROJECT=YOUR_PROJECT
gcloud auth configure-docker ${REGION}-docker.pkg.dev
docker build -t ${REGION}-docker.pkg.dev/${PROJECT}/strava-watch/strava-watch:latest .
docker push ${REGION}-docker.pkg.dev/${PROJECT}/strava-watch/strava-watch:latest
```

Then set `image` in `terraform.tfvars` to that URI and re-apply.

## GitHub Actions (WIF)

After `terraform apply`, copy outputs into repository **variables** (not secrets with key files):

- `GCP_PROJECT_ID`
- `GCP_WORKLOAD_IDENTITY_PROVIDER` = `workload_identity_provider` output
- `GCP_SERVICE_ACCOUNT` = `deploy_service_account` output
- optional `GCP_AR_REGION` (default `us-east1`)
- optional `GCP_AR_REPO` (default `strava-watch`)

The `GCP deploy` workflow authenticates with OIDC, pushes the image, and runs Terraform. The container workflow can also publish to Artifact Registry when those variables are set.

## Runtime configuration

Cloud Run services receive:

- `STRAVA_WATCH_REGION` — routing.py region id
- `REDIS_URL` — Memorystore host for that region
- `CACHE_TTL_SECONDS=10`
- `PACE_MODEL_PATH=/app/models/pace_decay.onnx`

Keep Strava client secrets and any future credentials in Secret Manager or GitHub Actions secrets, never in this repository.
