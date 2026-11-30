# Policies
- Security rules live in `agents/security_reviewer/rules.py` (SQL-PRIVATE, SQL-PEERING, OPEN-CIDR, PUBLIC-IAM,
  PRIMITIVE-ROLE, SA-KEY, BUCKET-UBLA/PAP, HARDCODED-SECRET, RUN-INGRESS, CMEK, LABELS, HARDCODED-PROJECT).
  FAIL blocks and sends the Terraform back to the generator; WARN is reported.
- `cost_assumptions.yaml` holds the indicative price ranges the FinOps agent uses. They are assumptions, not live prices.
Phase 5 adds org-level checks (VPC-SC coverage, org policy constraints).
