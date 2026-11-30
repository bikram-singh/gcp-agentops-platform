# Phase 4: web UI (design-only) on Cloud Run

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
