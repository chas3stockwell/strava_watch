# GCP deployment

`.github/workflows/gcp-deploy.yml` has two modes. **`cloud-run-lite` is the default** and is what runs on every push to `main`.

| Mode | When it runs | Idle cost |
|------|----------------|-----------|
| `cloud-run-lite` (default) | Push to `main`, or Actions → Run workflow with this choice | ~$0/mo (scales to zero) |
| `full-terraform` (opt-in) | Actions → Run workflow, and only if you select `full-terraform` | ~$170/mo |

The job skips cleanly when `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, or `GCP_SERVICE_ACCOUNT` is unset. Pushes to `main` never run `terraform apply`.

## Default: cloud-run-lite

One Cloud Run service, `strava-watch-us-east1`, in `${GCP_AR_REGION:-us-east1}`:

- `--allow-unauthenticated`
- `--min-instances=0 --max-instances=5`
- `--cpu=1 --memory=512Mi --port=8080`
- `--set-env-vars=REGION=us-east-1,PACE_MODEL_PATH=/app/models/pace_decay.onnx,LOG_LEVEL=INFO`

The workflow builds the image, pushes it to

`${GCP_AR_REGION:-us-east1}-docker.pkg.dev/${GCP_PROJECT_ID}/${GCP_AR_REPO:-strava-watch}/strava-watch:<git sha>`

and deploys with `gcloud run deploy strava-watch-us-east1`. It then smoke-checks the revision:

```bash
curl -fsS "${SERVICE_URL}/health"
```

This path does not create Memorystore, Serverless VPC Access connectors, or a Global Load Balancer. With minimum instances at 0, Cloud Run bills only while the service is handling a request, so an idle service is about $0/mo. The process uses the in-memory projection cache unless you set `REDIS_URL` on the service yourself.

### Why `/health` on Cloud Run

Cloud Run reserves `/healthz` at the Google frontend. A request to `https://<service>/healthz` is answered with **404** before it reaches the container, so a smoke check against `/healthz` fails even when the process is healthy.

`GET /health` and `GET /healthz` are the same FastAPI handler and return the same payload. Use `/health` for anything that goes through the Cloud Run URL (the workflow smoke check, uptime checks, a browser). Keep `/healthz` for local runs, Docker Compose, and Kubernetes, where that path is not intercepted. The optional Terraform startup probe calls `/healthz` on the container port directly and does not go through the Google frontend.

### Repository variables

Set these as repository **variables** (Workload Identity Federation; no JSON keys):

- `GCP_PROJECT_ID`
- `GCP_WORKLOAD_IDENTITY_PROVIDER`
- `GCP_SERVICE_ACCOUNT`
- optional `GCP_AR_REGION` (default `us-east1`)
- optional `GCP_AR_REPO` (default `strava-watch`)

The container workflow can also publish to Artifact Registry when those variables are set. The deploy service account needs to push images and deploy Cloud Run (`roles/run.admin`, `roles/artifactregistry.writer`, `roles/iam.serviceAccountUser`). The Artifact Registry repository must exist before the first lite deploy. Create it once if you have not applied Terraform:

```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com
gcloud artifacts repositories create strava-watch \
  --repository-format=docker --location=us-east1
```

`full-terraform` creates that `strava-watch` repository in `us-east1` as part of its apply.

## Optional: full-terraform (~$170/mo)

The multi-region stack matches `src/strava_watch/routing.py` and is **not** applied on push. Run it only from Actions:

1. Open **Actions → GCP deploy → Run workflow**.
2. Set `deploy_mode` to `full-terraform` (the dropdown defaults to `cloud-run-lite`).
3. Run the workflow.

That dispatch builds and pushes the same image, then runs `terraform init` and `terraform apply -auto-approve` in `infra/gcp`. Leaving the choice at `cloud-run-lite` deploys only the single Cloud Run service above.

The apply stands up three CPU Cloud Run services, three Memorystore Redis instances (10-second projection TTL), three Serverless VPC Access connectors, and a Global External Application Load Balancer that fails over across regions when a backend is unavailable (Scenario C). That is the ~$170/mo idle cost. Cloud Run reaches Redis over Direct VPC Egress; the connectors stay provisioned as well.

| routing.py        | GCP region        |
|-------------------|-------------------|
| `us-east-1`       | `us-east1`        |
| `eu-central-1`    | `europe-west3`    |
| `ap-northeast-1`  | `asia-northeast1` |

### First-time apply from a workstation

Requires a GCP project with billing, `gcloud`, and Terraform >= 1.6.

```bash
gcloud auth login
gcloud config set project YOUR_PROJECT
cd infra/gcp
cp terraform.tfvars.example terraform.tfvars   # edit project_id and image
terraform init
terraform apply
```

Build and push the image, set `image` in `terraform.tfvars` to that URI, and apply again:

```bash
REGION=us-east1
PROJECT=YOUR_PROJECT
gcloud auth configure-docker ${REGION}-docker.pkg.dev
docker build -t ${REGION}-docker.pkg.dev/${PROJECT}/strava-watch/strava-watch:latest .
docker push ${REGION}-docker.pkg.dev/${PROJECT}/strava-watch/strava-watch:latest
```

After the first apply, copy outputs into the repository variables listed above:

- `GCP_WORKLOAD_IDENTITY_PROVIDER` = `workload_identity_provider` output
- `GCP_SERVICE_ACCOUNT` = `deploy_service_account` output

### Runtime configuration (Terraform services)

Each regional Cloud Run service receives:

- `STRAVA_WATCH_REGION` — routing.py region id
- `REDIS_URL` — Memorystore host for that region
- `CACHE_TTL_SECONDS=10`
- `PACE_MODEL_PATH=/app/models/pace_decay.onnx`

The `cloud-run-lite` service does not set `STRAVA_WATCH_REGION` or `REDIS_URL`. The process defaults its served region to `us-east-1` and uses the in-memory cache.

Keep Strava client secrets and any future credentials in Secret Manager or GitHub Actions secrets, never in this repository.
