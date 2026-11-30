"""AgentOps UI: type a request, watch the pipeline design, review and cost it.

Design-only by default on Cloud Run (AGENTOPS_DEPLOY_ENABLED=false): the plan, approve and apply steps stay
on a human's machine. Run locally with:  uvicorn ui.app:app --reload
"""
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel, Field

from agents.orchestrator.agent import root_agent

APP_NAME = "gcp-agentops-platform"
app = FastAPI(title="GCP AgentOps Platform")


class RunRequest(BaseModel):
    request: str = Field(min_length=10, max_length=2000)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/run")
async def run(body: RunRequest) -> dict:
    sessions = InMemorySessionService()
    sid = uuid.uuid4().hex
    await sessions.create_session(app_name=APP_NAME, user_id="ui", session_id=sid)
    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=sessions)
    msg = types.Content(role="user", parts=[types.Part(text=body.request)])
    steps: list[dict] = []
    try:
        async for event in runner.run_async(user_id="ui", session_id=sid, new_message=msg):
            if event.content and event.content.parts:
                text = "".join(p.text or "" for p in event.content.parts).strip()
                if text:
                    steps.append({"agent": event.author, "text": text})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Pipeline failed: {type(exc).__name__}") from exc
    return {"steps": steps}


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GCP AgentOps Platform</title>
<style>
 body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
 textarea{width:100%;height:90px;padding:.6rem;font:inherit;box-sizing:border-box}
 button{padding:.6rem 1.2rem;font:inherit;cursor:pointer;margin-top:.5rem}
 .step{border:1px solid #d0d0d0;border-radius:8px;margin:.8rem 0;overflow:hidden}
 .step h3{margin:0;padding:.4rem .8rem;background:#f1f3f5;font-size:.9rem;text-transform:uppercase;letter-spacing:.04em}
 .step pre{margin:0;padding:.8rem;white-space:pre-wrap;word-break:break-word;font-size:.9rem}
 .note{color:#555;font-size:.9rem}
</style></head><body>
<h1>GCP AgentOps Platform</h1>
<p class="note">Describe the infrastructure in plain English. Agents design it, write Terraform, review it for security and estimate cost.
Planning and deploying run from your own machine after you approve.</p>
<textarea id="req" placeholder="e.g. A private Cloud SQL Postgres instance with a VPC in asia-south1"></textarea><br>
<button id="go">Run pipeline</button> <span id="status" class="note"></span>
<div id="out"></div>
<script>
const out=document.getElementById('out'),st=document.getElementById('status'),btn=document.getElementById('go');
btn.onclick=async()=>{
  const request=document.getElementById('req').value.trim();
  if(request.length<10){st.textContent='Please describe the request in a sentence or more.';return;}
  btn.disabled=true;out.textContent='';st.textContent='Running (this takes up to a minute)...';
  try{
    const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request})});
    const d=await r.json();
    if(!r.ok){st.textContent=d.detail||'Request failed';return;}
    for(const s of d.steps){
      const box=document.createElement('div');box.className='step';
      const h=document.createElement('h3');h.textContent=s.agent;
      const p=document.createElement('pre');p.textContent=s.text;
      box.append(h,p);out.append(box);
    }
    st.textContent='Done.';
  }catch(e){st.textContent='Network error';}
  finally{btn.disabled=false;}
};
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE
