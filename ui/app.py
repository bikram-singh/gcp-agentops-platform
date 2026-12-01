"""AgentOps UI: type a request, watch the pipeline design, review and cost it.

Design-only by default on Cloud Run (AGENTOPS_DEPLOY_ENABLED=false). For the full flow (design, plan, approve,
deploy, teardown) run it on your own machine with AGENTOPS_UI_ACTIONS=true:  uvicorn ui.app:app --host 127.0.0.1
"""
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel, Field

from agents.orchestrator.agent import root_agent
from ui.actions import router as actions_router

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
<style>
 :root{--bg:#0a0e1a;--card:rgba(255,255,255,.045);--line:rgba(255,255,255,.09);--text:#e8ebf5;--muted:#8d95ab;
       --a1:#4f8cff;--a2:#8b5cf6;--ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--mono:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace}
 *{box-sizing:border-box}
 html{color-scheme:dark}
 body{margin:0;min-height:100vh;color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
      background:radial-gradient(900px 500px at 10% -10%,rgba(79,140,255,.22),transparent 60%),
                 radial-gradient(800px 500px at 100% 0%,rgba(139,92,246,.20),transparent 55%),var(--bg)}
 .wrap{max-width:1040px;margin:0 auto;padding:2rem 1.2rem 4rem}
 header{display:flex;align-items:center;gap:.9rem;margin-bottom:.4rem}
 .logo{width:46px;height:46px;border-radius:13px;background:linear-gradient(135deg,var(--a1),var(--a2));display:grid;place-items:center;
       box-shadow:0 8px 30px rgba(79,140,255,.35)}
 .logo svg{width:26px;height:26px}
 h1{margin:0;font-size:1.7rem;letter-spacing:-.02em}
 h1 span{background:linear-gradient(90deg,var(--a1),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent}
 .sub{color:var(--muted);margin:.2rem 0 1.1rem;max-width:760px}
 .flow{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center;margin:.2rem 0 1.2rem;font-size:.78rem;color:var(--muted)}
 .flow b{font-weight:500;padding:.18rem .6rem;border:1px solid var(--line);border-radius:99px;background:var(--card)}
 .flow i{font-style:normal;opacity:.5}
 .flow b.human{border-color:rgba(245,158,11,.5);color:#fbbf24}
 .banner{display:flex;gap:.6rem;align-items:center;padding:.7rem 1rem;border-radius:12px;background:var(--card);border:1px solid var(--line);
         margin:.4rem 0 1.2rem;font-size:.88rem;color:var(--muted)}
 .banner:before{content:"";width:9px;height:9px;border-radius:50%;background:var(--ok);box-shadow:0 0 12px var(--ok);flex:none}
 .card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:1.2rem;backdrop-filter:blur(6px);margin-bottom:1.2rem}
 .tabs{display:inline-flex;gap:.25rem;padding:.25rem;border-radius:99px;background:var(--card);border:1px solid var(--line);margin-bottom:1.1rem}
 .tab{background:none;border:0;color:var(--muted);padding:.5rem 1.1rem;border-radius:99px;font:inherit;cursor:pointer;margin:0;transition:.15s}
 .tab:hover{color:var(--text)}
 .tab.on{background:linear-gradient(135deg,var(--a1),var(--a2));color:#fff;font-weight:600;box-shadow:0 4px 18px rgba(79,140,255,.35)}
 textarea,input{width:100%;font:inherit;color:var(--text);background:rgba(0,0,0,.28);border:1px solid var(--line);border-radius:12px;padding:.8rem .9rem;outline:none;transition:.15s}
 textarea{height:110px;resize:vertical}
 textarea:focus,input:focus{border-color:var(--a1);box-shadow:0 0 0 3px rgba(79,140,255,.2)}
 ::placeholder{color:#5d657a}
 .chips{display:flex;flex-wrap:wrap;gap:.4rem;margin:.7rem 0 .2rem}
 .chip{font:inherit;font-size:.8rem;color:var(--muted);background:var(--card);border:1px solid var(--line);border-radius:99px;padding:.3rem .75rem;cursor:pointer;margin:0;transition:.15s}
 .chip:hover{color:var(--text);border-color:var(--a1)}
 button{font:inherit;cursor:pointer;margin:.2rem .35rem .2rem 0;border-radius:10px;padding:.45rem 1rem;border:1px solid var(--line);background:var(--card);color:var(--text);transition:.15s}
 button:hover:not(:disabled){filter:brightness(1.15)}
 button:disabled{opacity:.5;cursor:default}
 button.primary{background:linear-gradient(135deg,var(--a1),var(--a2));border:0;color:#fff;font-weight:600;padding:.65rem 1.4rem;box-shadow:0 6px 22px rgba(79,140,255,.35)}
 button.ok{background:var(--ok);border:0;color:#04210f;font-weight:600}
 button.danger{background:rgba(239,68,68,.12);color:#fca5a5;border:1px solid rgba(239,68,68,.5)}
 .bar{display:flex;align-items:center;gap:.8rem;margin-top:.8rem;flex-wrap:wrap}
 .note{color:var(--muted);font-size:.88rem}
 .step{border:1px solid var(--line);border-radius:14px;margin:.8rem 0;overflow:hidden;background:rgba(0,0,0,.2)}
 .step h3{margin:0;padding:.5rem .9rem;font-size:.74rem;text-transform:uppercase;letter-spacing:.09em;color:var(--a1);
          background:rgba(79,140,255,.08);border-bottom:1px solid var(--line)}
 .step pre{margin:0;padding:.9rem;white-space:pre-wrap;word-break:break-word;font:.84rem/1.55 var(--mono);color:#cdd3e6;max-height:420px;overflow:auto}
 h2{margin:0 0 .2rem;font-size:1.05rem}
 table{width:100%;border-collapse:collapse;margin-top:.6rem}
 th{color:var(--muted);font-weight:500;font-size:.75rem;text-transform:uppercase;letter-spacing:.07em}
 th,td{border-bottom:1px solid var(--line);padding:.7rem .5rem;text-align:left;font-size:.9rem;vertical-align:top}
 tr:last-child td{border-bottom:0}
 td:first-child{font-family:var(--mono);font-size:.84rem}
 .badge{display:inline-block;padding:.15rem .7rem;border-radius:99px;font-size:.76rem;font-weight:600;background:rgba(255,255,255,.08);color:var(--muted)}
 .badge.planned{background:rgba(79,140,255,.16);color:#8fb4ff}
 .badge.approved{background:rgba(245,158,11,.16);color:#fbbf24}
 .badge.deployed,.badge.applied{background:rgba(34,197,94,.16);color:#4ade80}
 .badge.blocked,.badge.stale{background:rgba(239,68,68,.16);color:#fca5a5}
 .badge.destroyed{background:rgba(255,255,255,.06);color:#6b7388}
 .badge.designed{background:rgba(139,92,246,.16);color:#c4b5fd}
 #tdcount{opacity:.85}
</style></head><body><div class="wrap">
<header>
 <div class="logo"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 18a4 4 0 0 1-.5-7.97A5.5 5.5 0 0 1 17 8.5a3.75 3.75 0 0 1 .5 7.5"/><path d="M12 12v8M9 17l3 3 3-3"/></svg></div>
 <h1>GCP <span>AgentOps</span> Platform</h1>
</header>
<p class="sub">Describe the infrastructure in plain English. AI agents design it, write Terraform, review it for security, estimate cost and plan it.
You approve, deploy and delete.</p>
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
    b.className='banner';b.textContent='Full mode (local). Deploys go to project: '+m.sandbox+'. Only you can approve; the agents cannot.';loadRuns();}
  else{b.className='banner';b.textContent='Design-only mode: designs, reviews and costs. To deploy, run this UI on your machine with AGENTOPS_UI_ACTIONS=true.';}
})();
</script></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE
