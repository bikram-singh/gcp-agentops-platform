---
name: adk-agent-scaffold
description: Scaffold a new Google ADK agent folder under agents/ with root_agent, tools, prompt and tests. Use when adding or restructuring an agent.
---
1. Create `agents/<name>/{__init__.py,agent.py,prompts.py,tools.py,tests/test_agent.py}`.
2. `agent.py` exposes `root_agent` (google.adk.agents.Agent), model `gemini-2.5-flash` unless justified.
3. Tools are plain typed Python functions with docstrings; no cloud keys, use ADC.
4. Define the input/output JSON schema in docstring so the Orchestrator can call it (A2A-ready).
5. Add at least one pytest with a mocked model/tool.
