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
 body{font-family:system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
 textarea{width:100%;height:90px;padding:.6rem;font:inherit;box-sizing:border-box}
 button{padding:.45rem 1rem;font:inherit;cursor:pointer;margin:.2rem .3rem .2rem 0}
 button.primary{background:#1a73e8;color:#fff;border:0;border-radius:6px;padding:.6rem 1.2rem}
 button.danger{background:#fff;color:#b3261e;border:1px solid #b3261e;border-radius:6px}
 button.ok{background:#188038;color:#fff;border:0;border-radius:6px}
 button:disabled{opacity:.5;cursor:default}
 .step{border:1px solid #d0d0d0;border-radius:8px;margin:.8rem 0;overflow:hidden}
 .step h3{margin:0;padding:.4rem .8rem;background:#f1f3f5;font-size:.9rem;text-transform:uppercase;letter-spacing:.04em}
 .step pre{margin:0;padding:.8rem;white-space:pre-wrap;word-break:break-word;font-size:.9rem}
 .note{color:#555;font-size:.9rem}
 table{width:100%;border-collapse:collapse;margin-top:.5rem}
 th,td{border-bottom:1px solid #e3e3e3;padding:.45rem .5rem;text-align:left;font-size:.9rem;vertical-align:top}
 .badge{display:inline-block;padding:.1rem .55rem;border-radius:99px;font-size:.78rem;background:#e8eaed}
 .planned{background:#e8f0fe}.approved{background:#fef7e0}.applied{background:#e6f4ea}.blocked{background:#fce8e6}.destroyed{background:#f1f3f4;color:#777}
 .banner{padding:.6rem .8rem;border-radius:8px;background:#fef7e0;border:1px solid #f0d98a;margin:.6rem 0;font-size:.9rem}
 h2{margin-top:2rem}
 .tabs{margin:.8rem 0;border-bottom:1px solid #d0d0d0}
 .tab{background:none;border:0;border-bottom:3px solid transparent;padding:.5rem 1rem;margin:0;font:inherit;cursor:pointer}
 .tab.on{border-bottom-color:#1a73e8;font-weight:600}
 .deployed{background:#e6f4ea}
</style></head><body>
<h1>GCP AgentOps Platform</h1>
<p class="note">Describe the infrastructure in plain English. Agents design it, write Terraform, review it for security, estimate cost and plan it.
You approve, deploy and delete with the buttons below.</p>
<div id="modebanner"></div>
<div class="tabs"><button id="tab1" class="tab on">Design &amp; deploy</button><button id="tab2" class="tab">Delete resources <span id="tdcount"></span></button></div>
<div id="pane1">
<textarea id="req" placeholder="e.g. A private Cloud SQL Postgres instance with a VPC in asia-south1"></textarea><br>
<button id="go" class="primary">Design &amp; plan</button> <span id="status" class="note"></span>
<div id="out"></div>
<div id="runsbox" style="display:none">
<h2>Runs</h2>
<p class="note">Approve and delete ask you to type the run id. Cost shown is a monthly worst case, not what a short test costs.</p>
<table><thead><tr><th>Run</th><th>Status</th><th>Resources</th><th>Cost / month</th><th>Actions</th></tr></thead><tbody id="runs"></tbody></table>
</div>
</div>
<div id="pane2" style="display:none">
<p class="note">Deployed runs. Delete resources removes everything that run created in the sandbox project. Do it the same day for anything with an always-on cost.</p>
<span id="status2" class="note"></span>
<table><thead><tr><th>Run</th><th>Resources</th><th>Cost / month</th><th>Actions</th></tr></thead><tbody id="tdruns"></tbody></table>
<div id="out2"></div>
</div>
<script>
const out1=document.getElementById('out'),st1=document.getElementById('status'),out2=document.getElementById('out2'),st2=document.getElementById('status2'),btn=document.getElementById('go');
let out=out1,st=st1;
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
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE
