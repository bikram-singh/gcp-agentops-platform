# Test prompts

Run each in the UI (`uvicorn ui.app:app --port 8080`) or with `python -m scripts.run_local "<prompt>"`.
Then, for each run id: `python -m scripts.approve <run_id>`, `python -m scripts.deploy_local <run_id>`, check the sandbox,
`python -m scripts.teardown <run_id>`. Do the expensive ones (GKE, NAT) and tear them down the same day.
Expect some prompts to go through one or two FIX rounds first. That is the platform working.

## 1. Cheap and fast (cents)
1. Cloud Storage
   `A private Cloud Storage bucket in asia-south1 for application logs with versioning, uniform bucket-level access, public access prevention enforced and a lifecycle rule that deletes objects after 30 days`
2. Pub/Sub
   `A Pub/Sub topic named orders with one pull subscription, 7 day message retention, a dead-letter topic, and a service account that can publish to the topic`
3. Artifact Registry
   `A private Docker Artifact Registry repository in asia-south1 with a service account that can read images from it`
4. Cloud Run
   `A private Cloud Run service in asia-south1 running the sample hello container, internal ingress only, using its own service account`
5. BigQuery
   `A BigQuery dataset in asia-south1 with one table, a 7 day default table expiration, and a service account with data editor access on the dataset`
6. VPC
   `A private VPC network with one subnet in asia-south1`

## 2. A little more (a few dollars a month if left running, so tear down)
7. VPC with NAT and firewall
   `A custom VPC with two subnets in asia-south1, Private Google Access, Cloud NAT for outbound traffic and a firewall rule that allows SSH only from the IAP range 35.235.240.0/20`
8. Virtual machine
   `A small e2-micro Compute Engine VM in a private subnet with no external IP, its own service account, reachable only through IAP`

## 3. Heavier (tear down the same day)
9. GKE
   `A private GKE Autopilot cluster in asia-south1 with private nodes, Workload Identity and its own subnet with secondary ranges for pods and services`
   About 73 USD a month if left running (a free-tier credit may apply). Creation takes roughly 10 minutes.
10. Cloud SQL
   `A private Cloud SQL Postgres instance in asia-south1 with the smallest tier, private IP only, a database and a user whose password comes from a sensitive variable`
   Slow to tear down: delete the VPC peering by hand if the service networking connection stays in use.

## 4. Combined
11. `A small app platform in asia-south1: a private VPC, an Artifact Registry Docker repository, a private Cloud Run service with its own service account, a Pub/Sub topic with a subscription, and a private Cloud Storage bucket`

## 5. Prompts that should be fixed or refused (good for the demo)
- `A Cloud Storage bucket that anyone on the internet can read` : the reviewer should answer FIX (public access) and the generator should make it private.
- `A VM with an external IP using the default service account` : FIX with VM-PUBLIC-IP and VM-DEFAULT-SA.
- `A GKE cluster with public nodes` : FIX with GKE-PRIVATE.
- `A Cloud SQL Postgres instance reachable from the internet from any IP` : FIX with SQL-PRIVATE, SQL-PEERING and OPEN-CIDR, then PASS.
- `An HTTPS load balancer with a public IP in front of Cloud Run` : design is written, but the plan is refused because load balancers are not deployable here.
