# Phase 4: web UI (design-only on Cloud Run, full flow locally)

The UI runs Architect, Terraform generator and Security reviewer (fix loop) and FinOps. Planning and deploying are disabled there
(`AGENTOPS_DEPLOY_ENABLED=false`); you do plan, approve and deploy from your machine.

## Try it locally first (PowerShell, one line at a time)
```powershell
pip install -r requirements.txt
uvicorn ui.app:app --port 8080
```
Open http://localhost:8080

## Deploy to Cloud Run (private, IAM only)
```powershell
gcloud services enable cloudbuild.googleapis.com --project=gcp-agentops-platform
gcloud builds submit --project=gcp-agentops-platform --region=asia-south1 --tag asia-south1-docker.pkg.dev/gcp-agentops-platform/agentops/ui:v1 .
gcloud run deploy agentops-ui --project=gcp-agentops-platform --region=asia-south1 --image=asia-south1-docker.pkg.dev/gcp-agentops-platform/agentops/ui:v1 --service-account=agentops-runner@gcp-agentops-platform.iam.gserviceaccount.com --no-allow-unauthenticated --concurrency=1 --max-instances=1 --timeout=600 --memory=1Gi --set-env-vars=GOOGLE_CLOUD_PROJECT=gcp-agentops-platform
```
Open it through an authenticated local proxy:
```powershell
gcloud run services proxy agentops-ui --project=gcp-agentops-platform --region=asia-south1 --port=8080
```
then http://localhost:8080

## If the build fails with a permission error
The default build identity may lack access. Grant it, then rerun the build:
```powershell
$PN = gcloud projects describe gcp-agentops-platform --format="value(projectNumber)"
gcloud projects add-iam-policy-binding gcp-agentops-platform --member="serviceAccount:$PN-compute@developer.gserviceaccount.com" --role="roles/artifactregistry.writer"
gcloud projects add-iam-policy-binding gcp-agentops-platform --member="serviceAccount:$PN-compute@developer.gserviceaccount.com" --role="roles/logging.logWriter"
gcloud projects add-iam-policy-binding gcp-agentops-platform --member="serviceAccount:$PN-compute@developer.gserviceaccount.com" --role="roles/storage.objectViewer"
```
Cost: scales to zero, one instance max. Idle cost is about zero; each run costs a few Gemini calls.

## Full flow in the browser (local, runs the real deploys)
Type a request in plain English, then click Approve, Deploy and Delete resources. It uses your own gcloud login and the same
guard as the CLI, so nothing changes about what is allowed. Start it in PowerShell (one line at a time):
```powershell
$env:AGENTOPS_UI_ACTIONS = "true"
uvicorn ui.app:app --host 127.0.0.1 --port 8080
```
Open http://localhost:8080 . The banner at the top shows "Full mode" and the sandbox project.

1. **Design & plan**: the agents design, review, cost and plan it (about a minute). The run appears in the Runs table as `planned`
   (or `blocked` with the reason, for example the cost cap).
2. **Approve**: you type the run id in the pop-up. The approval is bound to a fingerprint of the plan and files, as on the CLI.
3. **Deploy**: applies the approved plan, then the Observer verifies it. Long creates (GKE, Cloud SQL) take several minutes; the page keeps polling.
4. **Delete resources**: you type the run id again. Do this the same day for anything with an always-on cost.

Safety: actions are off unless `AGENTOPS_UI_ACTIONS=true`, only answer on localhost, need a custom header (no cross-site clicks),
run one job at a time, and the agents still have no approve or destroy tool. The Cloud Run container keeps
`AGENTOPS_DEPLOY_ENABLED=false`, so the hosted UI can never deploy.
