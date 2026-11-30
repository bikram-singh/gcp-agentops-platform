# GCP AgentOps Platform
Multi-agent, GCP-only platform that turns a plain-English request into reviewed, costed, approved and deployed infrastructure.
Built with Claude Code (CLAUDE.md, skills, hooks, subagents, plugins, MCP) and Google ADK on Vertex AI.

Flow: request -> Architect -> Terraform generator -> Security reviewer (fix loop) -> FinOps -> human approval -> Deployer -> Observer -> BigQuery audit.

Status: Phase 0 (toolkit scaffold). See docs/PLAN.md.
