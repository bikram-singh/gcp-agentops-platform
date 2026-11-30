# Demo video script (target 4 minutes)

Record the terminal and browser at 1080p. Cloud SQL takes too long to apply live: show it from a recording or screenshots, and run the fast VPC live.
Tip: pre-run every command once so there are no surprises, then record. Cut waiting time in editing.

## Before recording (checklist)
- Sandbox `gcp-agentops-sandbox` is clean (only `default` network) and a budget alert exists.
- `.env` has the sandbox project and `AGENTOPS_AUDIT_TABLE`. `pytest -q` passes.
- Terminal font large; clear the screen; hide anything with credentials (`.env`, `API_Key.txt`).
- Browser tabs ready: GitHub repo (README diagram), Actions tab, BigQuery console audit table.

## Scene 1: The problem (0:00-0:25)
Show: the README diagram.
Say: "AI can write Terraform in seconds, but would you trust it with your cloud? This platform turns a plain-English request into reviewed, costed, human-approved infrastructure, and it only ever deploys to a sandbox."

## Scene 2: The fix loop (0:25-1:20)
Run: `python -m scripts.run_local "A Cloud SQL Postgres instance reachable from the internet from any IP"`
(or show the UI page with the same request)
Point out: the generator writes it open to 0.0.0.0/0, the reviewer answers FIX with SQL-PRIVATE, SQL-PEERING, OPEN-CIDR, the generator rewrites it as private IP with a KMS key, the reviewer answers PASS, FinOps prices it, the planner stops and says nothing has been created.
Say: "The verdict comes from deterministic rules, not the model's opinion. And the pipeline stops at a plan."

## Scene 3: The human holds the keys (1:20-2:30)
Use the fast VPC run: `python -m scripts.run_local "A private VPC network with one subnet in asia-south1"`
Run: `python -m scripts.approve <run_id>` and type the run id.
Say: "No agent can approve. This writes a fingerprint of the plan and the files. Change one byte after this and the apply is refused."
Run: `python -m scripts.deploy_local <run_id>`
Show: `gcloud compute networks list --project=gcp-agentops-sandbox` with the new VPC. Then `python -m scripts.teardown <run_id>`.

## Scene 4: It caught itself (2:30-3:10)
Tell the wrong-project story in 30 seconds: "My first deploy landed in the wrong project and the Observer still said healthy. The fix: force the sandbox project into Terraform, block mismatches in the plan guard, and check every resource's project after apply. Verify outcomes, not intentions."
Show: the guard test or the `not the sandbox` violation message.

## Scene 5: Claude Code toolkit and keyless CI (3:10-3:50)
Show: Claude Code with `/gcp-agentops:gcp-cost-check` (plugin skill), then the Actions tab with the green `ci` and `wif-check` runs.
Say: "Five skills, four subagents and three safety hooks packaged as a plugin. CI authenticates to Google Cloud with Workload Identity Federation: no keys anywhere."

## Scene 6: Audit and close (3:50-4:00)
Show: the BigQuery audit table rows.
Say: "Every plan, approval, apply and teardown is on record. Code and article links below."

## Don'ts
- Don't apply Cloud SQL live. Don't show the account billing page or any key.
- Don't claim live prices: say "indicative estimate".
