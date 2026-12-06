# Shared VPC (host + service project): one-time setup

The chip **Shared VPC (host + service project)** builds a real Shared VPC. The sandbox project is the **host**; a second project is the **service project**.
The app never gets organization roles, so a person with the Shared VPC Admin role does the attachment once. Until it is done (or while
`service_project_id` is empty) the platform blocks the plan in seconds with a message that says what is missing. Nothing is created.

Replace `ORG_ID` and `YOU` as needed. The platform project is never the host.

```bash
HOST=gcp-agentops-sandbox
SVC=gcp-agentops-sandbox-svc
ORG_ID=$(gcloud organizations list --format='value(ID)')
BILLING=$(gcloud billing projects describe $HOST --format='value(billingAccountName)' | sed 's#billingAccounts/##')

# 1. Create the service project under the same organization and link billing
gcloud projects create $SVC --organization=$ORG_ID
gcloud billing projects link $SVC --billing-account=$BILLING

# 2. APIs (both projects)
gcloud services enable compute.googleapis.com iam.googleapis.com --project=$SVC
gcloud services enable compute.googleapis.com --project=$HOST

# 3. Let YOU enable Shared VPC (organization level role), then enable the host and attach the service project
gcloud organizations add-iam-policy-binding $ORG_ID --member=user:YOU --role=roles/compute.xpnAdmin
gcloud compute shared-vpc enable $HOST
gcloud compute shared-vpc associated-projects add $SVC --host-project=$HOST

# 4. Check
gcloud compute shared-vpc get-host-project $SVC
gcloud compute shared-vpc associated-projects list $HOST
```

Then give the platform the project name and redeploy it (adds Owner for the UI service account on the service project and the
`AGENTOPS_SERVICE_PROJECT` environment variable):

```bash
cd platform
terraform apply -var service_project_id=gcp-agentops-sandbox-svc
```

Notes
- Deleting a run removes the VM, service account, subnet grant and VPC. The attachment itself stays, so it is a one-time step.
- If the host or attachment is missing the plan stops with "Shared VPC is not enabled / not attached".
- The guard allows only VMs, disks, service accounts, IAM roles and APIs in the service project.
- Moving to a new account: repeat these steps with the new project names (see move-to-a-new-account.md).
