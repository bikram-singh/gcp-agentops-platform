# I built a GCP platform where AI agents design infrastructure, and a human still holds the keys

*Draft. Screenshots marked [IMG] still need to be added.*

Asking an AI to write Terraform is easy. Trusting what it wrote is the hard part. This is a build log of the **GCP AgentOps Platform**:
you describe infrastructure in plain English, a team of agents designs it, writes Terraform, reviews it for security, prices it, and only after
a human approves does it deploy to a sandbox project and verify the result. Everything runs on GCP services only, with Claude Code as the
development toolkit and Google ADK agents on Vertex AI (Gemini) as the runtime.

[IMG: architecture diagram from README]

## The pipeline
Request -> Architect -> Terraform generator <-> Security reviewer (fix loop) -> FinOps -> Deployer (plan) -> **human approval** -> Deployer (apply) -> Observer -> audit trail.

Two design choices carry most of the weight:

1. **The security review is code, not vibes.** An LLM writes a verdict, but the verdict comes from deterministic rules parsed from the HCL
   (private-only Cloud SQL, no `0.0.0.0/0`, no public IAM, no service account keys, no primitive roles, labels, and more).
   If any rule fails, the findings go back to the generator and it tries again, up to three times.
2. **Approval can't be given by an agent.** The agents have no approve tool. A human runs one command and types the run ID.
   That writes a fingerprint of the saved plan and the Terraform files. If a single byte changes afterwards, apply refuses.

## The fix loop, live
I asked for the worst thing I could think of: *"A Cloud SQL Postgres instance reachable from the internet from any IP."*
The architect complied, with warnings. The generator wrote an instance open to `0.0.0.0/0`. The reviewer answered **FIX**: `SQL-PRIVATE`,
`SQL-PEERING`, `OPEN-CIDR`. The generator rewrote it with private IP, VPC peering and a KMS key, and the second review returned **PASS**.
No human touched anything in between. [IMG: the UI showing FIX then PASS]

## The bug that taught me the most
My first real deployment was a VPC and a subnet. The Observer said healthy. The audit log said applied. Then I listed networks in the sandbox
project and my VPC wasn't there.

It had been created in the **platform** project instead. The generated Terraform didn't set a provider project, so Terraform fell back to
`GOOGLE_CLOUD_PROJECT` from my `.env`, which pointed at the platform project. My guard checked the project name I *passed in*, not where
resources *actually landed*.

The fix has three layers: force the sandbox project into every Terraform subprocess environment, make the plan guard read each resource's
project from the plan JSON and block a mismatch, and make the Observer check the project of every resource in state. The lesson: **verify
outcomes, not intentions.** A "healthy" report from an agent is a claim, and claims need a second source.

## A real Cloud SQL deployment
With the guards in place I ran *"A private Cloud SQL Postgres instance with a VPC in asia-south1."* It passed review on the first try and produced
a 13-resource plan within a USD 275 cap. I approved it, the Deployer applied it, and `gcloud sql instances list` showed one PostgreSQL 15 instance
with **no public address** and a private IP only. [IMG: gcloud output]

Teardown surfaced a problem you only meet on real GCP. The instance deleted fine, but removing the VPC peering failed with *"Producer services are
still using this connection."* The expensive resource was already gone, the tool reported the failure plainly, and the remaining resources were free.
It took a few hours for Google to release the connection, so I finished the cleanup by hand: delete the peering, then the reserved range, then the VPC. The sandbox ended clean. I also changed the generator prompt so future designs tell Terraform to abandon that connection on destroy. That change is in place but I have not yet confirmed it on a second Cloud SQL run.

## What else is in the box
- **Claude Code toolkit, packaged as a plugin:** 5 skills, 4 subagents, 3 hooks (block destructive shell commands, format and validate Terraform on edit,
  scan on stop) and a GitHub MCP server. It installs from GitHub with two commands (`/plugin marketplace add bikram-singh/gcp-agentops-platform`, then `/plugin install gcp-agentops@gcp-agentops-marketplace`); I tested it from an empty folder.
- **Keyless CI:** GitHub Actions authenticates to GCP with Workload Identity Federation, limited to one repo and the `main` branch. No service account keys anywhere.
  (verified: the `wif-check` workflow authenticated and ran read-only gcloud commands with no keys)
- **A design-only web UI on Cloud Run,** private, running as a least-privilege service account. In that environment planning and deploying are switched off.
- **Audit trail:** local JSONL, with an optional BigQuery table created by Terraform. I first thought it was working because the code returned no error; it wasn't, because a malformed `.env` line meant the table setting was never read. Failures now print a warning. (verified: a test event written by the platform appears in the BigQuery table)

## Honest limits
- Costs come from an assumption table, not live prices. The tool says so on every estimate, and one run produced a range of USD 8-70 because the tier was a variable.
- PASS means the rules passed, not that apply will succeed. Cloud SQL with a customer-managed key, for example, needs key-access grants the generator doesn't always add.
- The rules cover a defined list of patterns. They don't replace a full policy engine like Organization Policy or VPC Service Controls.
- Everything deploys to a sandbox project with a budget alert, and teardown is a human command.

## What I'd do next
Read variable defaults in the cost estimator, record refused runs as `refused` in the audit trail, add Checkov to the review step, and host the
agents on Agent Engine.

Code: https://github.com/bikram-singh/gcp-agentops-platform
