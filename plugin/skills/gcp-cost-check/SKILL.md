---
name: gcp-cost-check
description: Estimate monthly cost of a Terraform plan or design and flag cheaper options. Use before any deploy and for FinOps agent logic.
---
List each billable resource with size, region, hours and unit price source; total per month; flag always-on items (GKE, Cloud SQL, NAT, LB); suggest smaller or scheduled alternatives; note teardown steps. State assumptions; never present guessed prices as exact.
