"""AgentOps UI: type a request, watch the pipeline design, review and cost it.

Design-only by default on Cloud Run (AGENTOPS_DEPLOY_ENABLED=false). For the full flow (design, plan, approve,
deploy, teardown) run it on your own machine with AGENTOPS_UI_ACTIONS=true:  uvicorn ui.app:app --host 127.0.0.1
"""
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel, Field

from agents.orchestrator.agent import root_agent
from ui.actions import actions_enabled, router as actions_router

APP_NAME = "gcp-agentops-platform"
app = FastAPI(title="GCP AgentOps Platform")
app.include_router(actions_router)


class RunRequest(BaseModel):
    request: str = Field(min_length=10, max_length=2000)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/run")
async def run(body: RunRequest) -> dict:
    if actions_enabled():
        raise HTTPException(403, "Use the signed-in actions API.")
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


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GCP AgentOps Platform</title>
<link rel="icon" type="image/png" href="/assets/gcp-cloud.png">
<style>
 :root{--blue:#1f5fcf;--blue2:#2f74e6;--navy:#143a86;--bg:#eef2f9;--card:#fff;--line:#dbe3f1;--text:#1b2a4a;--muted:#6a7896;
       --ok:#1e9e4a;--okbg:#dcf5e1;--warn:#b7791f;--warnbg:#fdf0d3;--bad:#c2332b;--badbg:#fde4e2;--mono:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace}
 *{box-sizing:border-box}
 body{margin:0;min-height:100vh;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 .hero{background:linear-gradient(135deg,var(--navy),var(--blue) 55%,var(--blue2));color:#fff;padding:1.6rem 1.2rem 1.5rem;box-shadow:0 6px 24px rgba(31,95,207,.25)}
 .hero .in{max-width:1040px;margin:0 auto;display:flex;gap:1rem;align-items:center}
 .logo{width:60px;height:60px;border-radius:16px;background:#fff;display:grid;place-items:center;flex:none;box-shadow:0 4px 14px rgba(0,0,0,.2)}
 .logo img{width:44px;height:44px;display:block}
 .hero h1{margin:0;font-size:1.75rem;letter-spacing:-.02em}
 .hero p{margin:.15rem 0 0;color:rgba(255,255,255,.82)}
 .wrap{max-width:1040px;margin:0 auto;padding:1.3rem 1.2rem 4rem}
 .flow{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center;margin:0 0 1rem;font-size:.78rem;color:var(--muted)}
 .flow b{font-weight:600;padding:.2rem .65rem;border:1px solid var(--line);border-radius:99px;background:#fff;color:var(--navy)}
 .flow i{font-style:normal;opacity:.6}
 .flow b.human{background:var(--warnbg);border-color:#f0d08a;color:var(--warn)}
 .banner{display:flex;gap:.6rem;align-items:center;padding:.7rem 1rem;border-radius:12px;background:#fff;border:1px solid var(--line);
         border-left:4px solid var(--ok);margin:0 0 1.1rem;font-size:.88rem;color:var(--muted)}
 .card{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--blue);border-radius:14px;padding:1.2rem;margin-bottom:1.2rem;box-shadow:0 2px 10px rgba(31,60,120,.06)}
 .tabs{display:inline-flex;gap:.25rem;padding:.25rem;border-radius:99px;background:#fff;border:1px solid var(--line);margin-bottom:1.1rem}
 .tab{background:none;border:0;color:var(--muted);padding:.5rem 1.1rem;border-radius:99px;font:inherit;cursor:pointer;margin:0;transition:.15s}
 .tab:hover{color:var(--navy)}
 .tab.on{background:var(--blue);color:#fff;font-weight:600;box-shadow:0 4px 14px rgba(31,95,207,.35)}
 textarea,input{width:100%;font:inherit;color:var(--text);background:#f8faff;border:1px solid var(--line);border-radius:10px;padding:.8rem .9rem;outline:none;transition:.15s}
 textarea{height:110px;resize:vertical}
 textarea:focus,input:focus{border-color:var(--blue);box-shadow:0 0 0 3px rgba(31,95,207,.15);background:#fff}
 ::placeholder{color:#97a3bd}
 .chips{display:flex;flex-wrap:wrap;gap:.4rem;margin:.7rem 0 .2rem}
 .chip{font:inherit;font-size:.8rem;color:var(--navy);background:#eaf0fc;border:1px solid #cfdcf6;border-radius:99px;padding:.3rem .75rem;cursor:pointer;margin:0;transition:.15s}
 .chip:hover{background:var(--blue);color:#fff;border-color:var(--blue)}
 button{font:inherit;cursor:pointer;margin:.2rem .35rem .2rem 0;border-radius:10px;padding:.45rem 1rem;border:1px solid var(--line);background:#fff;color:var(--text);transition:.15s}
 button:hover:not(:disabled){filter:brightness(.96)}
 button:disabled{opacity:.5;cursor:default}
 button.primary{background:var(--blue);border:0;color:#fff;font-weight:600;padding:.65rem 1.4rem;box-shadow:0 6px 18px rgba(31,95,207,.3)}
 button.ok{background:var(--ok);border:0;color:#fff;font-weight:600}
 button.danger{background:#fff;color:var(--bad);border:1px solid #e8aaa6}
 button.danger:hover:not(:disabled){background:var(--badbg)}
 .bar{display:flex;align-items:center;gap:.8rem;margin-top:.8rem;flex-wrap:wrap}
 .note{color:var(--muted);font-size:.88rem}
 .step{border:1px solid var(--line);border-radius:12px;margin:.8rem 0;overflow:hidden;background:#fff;box-shadow:0 2px 8px rgba(31,60,120,.05)}
 .step h3{margin:0;padding:.55rem .95rem;font-size:.74rem;text-transform:uppercase;letter-spacing:.09em;color:#fff;background:var(--blue)}
 .step pre{margin:0;padding:.9rem;white-space:pre-wrap;word-break:break-word;font:.84rem/1.55 var(--mono);color:#26365a;background:#f8faff;max-height:420px;overflow:auto}
 h2{margin:0 0 .2rem;font-size:1.05rem;color:var(--navy)}
 table{width:100%;border-collapse:collapse;margin-top:.8rem;border-radius:10px;overflow:hidden}
 th{background:var(--blue);color:#fff;font-weight:600;font-size:.74rem;text-transform:uppercase;letter-spacing:.07em}
 th,td{border-bottom:1px solid var(--line);padding:.7rem .75rem;text-align:left;font-size:.9rem;vertical-align:top}
 tbody tr:nth-child(even){background:#f8faff}
 tr:last-child td{border-bottom:0}
 td:first-child{font-family:var(--mono);font-size:.84rem}
 .badge{display:inline-block;padding:.15rem .7rem;border-radius:99px;font-size:.76rem;font-weight:700;background:#e8ecf4;color:var(--muted)}
 .badge.planned{background:#dce8ff;color:var(--blue)}
 .badge.approved{background:var(--warnbg);color:var(--warn)}
 .badge.deployed,.badge.applied{background:var(--okbg);color:var(--ok)}
 .badge.blocked,.badge.stale{background:var(--badbg);color:var(--bad)}
 .badge.destroyed{background:#eceff5;color:#8793ad}
 .badge.designed{background:#ece4fb;color:#6b46c1}
 #tdcount{opacity:.9}
</style></head><body>
<div class="hero"><div class="in">
 <div class="logo"><img src="/assets/gcp-cloud.png" alt="Google Cloud"></div>
 <div><h1>GCP AgentOps Platform</h1><p>Describe the infrastructure in plain English. AI agents design, review and cost it. You approve, deploy and delete.</p></div>
</div></div>
<div class="wrap">
<div class="flow"><b>Architect</b><i>→</i><b>Terraform</b><i>→</i><b>Security review</b><i>→</i><b>FinOps</b><i>→</i><b>Plan</b><i>→</i><b class="human">You approve</b><i>→</i><b>Deploy</b><i>→</i><b>Observe</b></div>
<div id="modebanner"></div>
<div class="tabs"><button id="tab1" class="tab on">Design &amp; deploy</button><button id="tab2" class="tab">Delete resources <span id="tdcount"></span></button></div>
<div id="pane1">
<div class="card">
<textarea id="req" placeholder="e.g. A private Cloud SQL Postgres instance with a VPC in asia-south1"></textarea>
<div class="chips">
 <button class="chip" data-t="A private Cloud Storage bucket for uploads and a Pub/Sub topic with a dead-letter topic in asia-south1. Use Google-managed encryption, do not create any KMS keys.">Bucket + Pub/Sub</button>
 <button class="chip" data-t="A private Cloud Run service in asia-south1 with its own service account, internal ingress only.">Private Cloud Run</button>
 <button class="chip" data-t="A small e2-micro VM in asia-south1 with no external IP, its own service account, and Shielded VM enabled, in a new custom VPC with a subnet.">Private VM</button>
 <button class="chip" data-t="A private GKE Autopilot cluster in asia-south1 with private nodes, Workload Identity and its own subnet with secondary ranges for pods and services. Do not create Cloud NAT or a Cloud Router.">GKE Autopilot</button>
 <button class="chip" data-t="A public Cloud Storage bucket that anyone on the internet can read.">Insecure ask (should be fixed)</button>
</div>
<div class="bar"><button id="go" class="primary">Design &amp; plan</button><span id="status" class="note"></span></div>
</div>
<div id="out"></div>
<div id="runsbox" class="card" style="display:none">
<h2>Runs</h2>
<p class="note" style="margin:.1rem 0 0">Approve and delete ask you to type the run id. Cost is a monthly worst case, not what a short test costs.</p>
<table><thead><tr><th>Run</th><th>Status</th><th>Resources</th><th>Cost / month</th><th>Actions</th></tr></thead><tbody id="runs"></tbody></table>
</div>
</div>
<div id="pane2" style="display:none">
<div class="card">
<h2>Deployed runs</h2>
<p class="note" style="margin:.1rem 0 0">Delete resources removes everything that run created in the sandbox project. Do it the same day for anything with an always-on cost.</p>
<div class="bar"><span id="status2" class="note"></span></div>
<table><thead><tr><th>Run</th><th>Resources</th><th>Cost / month</th><th>Actions</th></tr></thead><tbody id="tdruns"></tbody></table>
</div>
<div id="out2"></div>
</div>
<script>
const out1=document.getElementById('out'),st1=document.getElementById('status'),out2=document.getElementById('out2'),st2=document.getElementById('status2'),btn=document.getElementById('go');
let out=out1,st=st1;
document.querySelectorAll('.chip').forEach(c=>{c.onclick=()=>{const t=document.getElementById('req');t.value=c.dataset.t;t.focus();};});
const LABEL={planned:'Planned',approved:'Approved',applied:'Deployed',destroyed:'Destroyed',blocked:'Blocked',stale:'Stale (re-plan)',designed:'Designed'};
function showTab(n){document.getElementById('pane1').style.display=n===1?'block':'none';document.getElementById('pane2').style.display=n===2?'block':'none';document.getElementById('tab1').className='tab'+(n===1?' on':'');document.getElementById('tab2').className='tab'+(n===2?' on':'');}
document.getElementById('tab1').onclick=()=>showTab(1);document.getElementById('tab2').onclick=()=>showTab(2);
const H={'Content-Type':'application/json','X-AgentOps-Action':'1'};
let actions=false;
function addSteps(steps,reset){
  if(reset)out.textContent='';
  for(const s of steps){
    const box=document.createElement('div');box.className='step';
    const h=document.createElement('h3');h.textContent=s.agent;
    const p=document.createElement('pre');p.textContent=s.text;
    box.append(h,p);out.append(box);
  }
}
async function poll(jobId,label){
  st.textContent=label+' ... running (can take several minutes)';
  while(true){
    await new Promise(r=>setTimeout(r,3000));
    const r=await fetch('/api/jobs/'+jobId,{headers:H});const j=await r.json();
    if(!r.ok){st.textContent=j.detail||'Job lookup failed';return;}
    addSteps(j.steps,true);
    if(j.state==='done'){st.textContent=label+': done.';break;}
    if(j.state==='failed'){st.textContent=label+' failed: '+j.error;break;}
  }
  btn.disabled=false;loadRuns();
}
async function act(path,body,label,tab){
  if(tab===2){out=out2;st=st2;}else{out=out1;st=st1;}
  const r=await fetch(path,{method:'POST',headers:H,body:JSON.stringify(body||{})});
  const d=await r.json();
  if(!r.ok){st.textContent='Error: '+(typeof d.detail==='string'?d.detail:JSON.stringify(d.detail));return;}
  if(d.job_id){btn.disabled=true;poll(d.job_id,label);}else{loadRuns();}
}
function cell(t){const td=document.createElement('td');if(t instanceof Node)td.append(t);else td.textContent=t??'';return td;}
function button(txt,cls,fn){const b=document.createElement('button');b.textContent=txt;b.className=cls||'';b.onclick=fn;return b;}
function confirmBox(acts,run,label,cls,path,label2,msg,tab){
  acts.append(button(label,cls,()=>{
    acts.textContent='';
    const m=document.createElement('div');m.className='note';m.textContent=msg;
    const inp=document.createElement('input');inp.placeholder='type: '+run.run_id;inp.style.width='15rem';
    const go=button(label==='Delete resources'?'Confirm delete':'Confirm '+label.toLowerCase(),cls,()=>{
      const target=tab===2?st2:st1;
      if(inp.value.trim()!==run.run_id){target.textContent='The text does not match the run id ('+run.run_id+').';return;}
      act(path,{confirm:inp.value.trim()},label2,tab);});
    const no=button('Cancel','',()=>loadRuns());
    acts.append(m,inp,go,no);inp.focus();}));
}
function costText(run){return run.cost?('USD '+run.cost.low+'-'+run.cost.high+' (cap '+run.cost.cap+')'):'';}
async function loadRuns(){
  const r=await fetch('/api/runs',{headers:H});if(!r.ok)return;
  const d=await r.json();
  const tb=document.getElementById('runs'),tdb=document.getElementById('tdruns');tb.textContent='';tdb.textContent='';
  let deployed=0;
  for(const run of d.runs){
    const tr=document.createElement('tr');
    const b=document.createElement('span');b.className='badge '+(run.status==='applied'?'deployed':run.status);b.textContent=LABEL[run.status]||run.status;
    const acts=document.createElement('div');
    if(run.status==='planned'||run.status==='stale')
      confirmBox(acts,run,'Approve','ok','/api/actions/'+run.run_id+'/approve','Approve','Approving lets the Deployer create '+run.resources+' resources in '+run.project+'.',1);
    if(run.status==='approved')acts.append(button('Deploy','primary',()=>act('/api/actions/'+run.run_id+'/deploy',{},'Deploy',1)));
    if(run.status==='applied'){
      deployed++;
      const n=document.createElement('div');n.className='note';n.textContent='Running in GCP. Delete it from the Delete resources tab.';acts.append(n);
      const tr2=document.createElement('tr');const acts2=document.createElement('div');
      confirmBox(acts2,run,'Delete resources','danger','/api/actions/'+run.run_id+'/teardown','Delete resources','This permanently DELETES every resource of this run in '+run.project+'.',2);
      tr2.append(cell(run.run_id),cell(run.resources),cell(costText(run)),cell(acts2));tdb.append(tr2);
    }
    if(run.status==='blocked'&&run.violations.length){const p=document.createElement('div');p.className='note';p.textContent=run.violations.join(' | ');acts.append(p);}
    tr.append(cell(run.run_id),cell(b),cell(run.resources),cell(costText(run)),cell(acts));tb.append(tr);
  }
  if(!deployed){const tr=document.createElement('tr');tr.append(cell('Nothing is deployed right now, so there is nothing to delete.'),cell(''),cell(''),cell(''));tdb.append(tr);}
  document.getElementById('tdcount').textContent=deployed?'('+deployed+')':'';
}
btn.onclick=async()=>{
  const request=document.getElementById('req').value.trim();
  if(request.length<10){st.textContent='Please describe the request in a sentence or more.';return;}
  if(actions){await act('/api/actions/design',{request},'Design & plan');return;}
  btn.disabled=true;out.textContent='';st.textContent='Running (this takes up to a minute)...';
  try{
    const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request})});
    const d=await r.json();
    if(!r.ok){st.textContent=d.detail||'Request failed';return;}
    addSteps(d.steps,true);st.textContent='Done.';
  }catch(e){st.textContent='Network error';}
  finally{btn.disabled=false;}
};
(async()=>{
  const m=await (await fetch('/api/mode')).json();actions=m.actions;
  const b=document.getElementById('modebanner');
  if(actions){document.getElementById('runsbox').style.display='block';
    b.className='banner';b.textContent=(m.hosted?'Signed in'+(m.user?' as '+m.user:'')+'. ':'Full mode (local). ')+'Deploys go to project: '+m.sandbox+'. Only you can approve; the agents cannot.';loadRuns();}
  else{b.className='banner';b.textContent='Design-only mode: designs, reviews and costs. To deploy, run this UI on your machine with AGENTOPS_UI_ACTIONS=true.';}
})();
</script></div></body></html>"""


_ICON = Path(__file__).parent / "assets" / "gcp-cloud.png"


@app.get("/assets/gcp-cloud.png")
def icon() -> Response:
    data = _ICON.read_bytes() if _ICON.exists() else b""
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE
