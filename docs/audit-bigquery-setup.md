# Audit trail in BigQuery (optional, PowerShell, one line at a time)

The platform always writes `output/audit.jsonl`. To also stream every event into BigQuery:

```powershell
gcloud services enable bigquery.googleapis.com --project=gcp-agentops-platform
bq --project_id=gcp-agentops-platform mk -d --location=asia-south1 agentops
bq --project_id=gcp-agentops-platform mk -t agentops.audit ts:TIMESTAMP,event:STRING,run_id:STRING,actor:STRING,details:STRING
pip install google-cloud-bigquery
```
Then add to `.env`:
```
AGENTOPS_AUDIT_TABLE=gcp-agentops-platform.agentops.audit
```
Check it: run any pipeline, then
```powershell
bq query --project_id=gcp-agentops-platform --use_legacy_sql=false "SELECT ts, event, run_id FROM agentops.audit ORDER BY ts DESC LIMIT 10"
```
If an insert fails, the run continues and the error is kept in the local row (`bq_error`).
