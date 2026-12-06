"""AgentOps UI: type a request, watch the pipeline design, review and cost it.

Design-only by default on Cloud Run (AGENTOPS_DEPLOY_ENABLED=false). For the full flow (design, plan, approve,
deploy, teardown) run it on your own machine with AGENTOPS_UI_ACTIONS=true:  uvicorn ui.app:app --host 127.0.0.1
"""
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel, Field

from agents.orchestrator.agent import root_agent
from ui.actions import actions_enabled, router as actions_router, start_reaper

APP_NAME = "gcp-agentops-platform"
app = FastAPI(title="GCP AgentOps Platform")
app.include_router(actions_router)
app.router.add_event_handler("startup", start_reaper)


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
 .dg{width:100%;height:auto;display:block;margin:.4rem 0}
 .dgtool{display:flex;justify-content:flex-end}
 .dgdet{margin:.3rem 0;padding:.6rem .8rem;border:1px solid #dfe5f1;border-radius:10px;background:#f8faff}
 .dgdet:empty{display:none}.dgdt{font-weight:700}.dgdet table{margin:.3rem 0;width:auto}.dgdet td{padding:.1rem .8rem .1rem 0;border:0;font-size:.85rem}.dgdet td.k{color:#5b6b82}
 .dgf{font-size:.85rem;margin-top:.25rem}.dgf.bad{color:#b3261e}.dgf.warn{color:#8a5a00}
 .runhead{margin:.2rem 0 .4rem}.runhead p{margin:.25rem 0}
 .archcard{border:1px solid #dfe5f1;border-radius:12px;padding:.8rem 1rem;margin:.8rem 0;background:#fff}
 .archhead{display:flex;justify-content:space-between;align-items:center;gap:.6rem}
 .archreq{margin:.4rem 0 .1rem;color:#43506a;font-size:.92rem}.archmeta{margin:.1rem 0 .4rem}.mono{font-family:ui-monospace,Consolas,monospace;font-weight:700}
 .dg text{font-family:inherit}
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
 .chips{display:flex;flex-wrap:wrap;gap:.17rem;margin:.7rem 0 .2rem}
 .cgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:.55rem;margin:.7rem 0 .3rem}
 .cgroup{border:1px solid #dfe6f5;border-radius:10px;padding:.4rem .5rem .45rem;background:#fafcff}
 .cgroup h4{margin:0 0 .3rem;font-size:.68rem;font-weight:700;color:#5a6a8c}
 .cgroup .chips{margin:0}
 .chip{font:inherit;font-size:.66rem;color:var(--navy);background:#eaf0fc;border:1px solid #cfdcf6;border-radius:99px;padding:.125rem .36rem;cursor:pointer;margin:0;transition:.15s}
 .chip small{font-size:.8em;opacity:.8}
 .chip.tested{background:#e6f4ea;border-color:#b7dfc1;color:#146c2e}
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
 .ph{display:grid;grid-template-columns:4fr 1fr 1fr 2fr;gap:.5rem;margin:0 0 1.1rem}
 .box{border:1.5px solid var(--c);border-radius:12px;padding:.4rem .5rem .55rem;background:#fff}
 .box .t{font-size:.7rem;text-transform:uppercase;letter-spacing:.1em;text-align:center;color:var(--c);font-weight:700;border-bottom:2px solid var(--c);padding-bottom:.2rem;margin-bottom:.45rem}
 .box .r{display:flex;gap:.3rem}
 .qb{flex-wrap:wrap;background:#eef8f0;border-color:#cfe3d4;color:#25643a;margin:0 0 1.1rem}
 .qb.warn{background:#fdf6e6;border-color:#f0d9a8;color:#8a5a12}
 .qb .qmsg{font-weight:400}.qb .qmsg b{font-weight:700}
 .qb .qlink{margin:0 0 0 .4rem;padding:0;background:none;border:0;color:inherit;text-decoration:underline;font-size:inherit;font-weight:600;cursor:pointer}
 .qb #qdetail{flex-basis:100%;background:#fff;color:#1f2a44;border-radius:10px;padding:.6rem .8rem;margin-top:.3rem}
 .qb #qdetail .qhead{font-weight:700;font-size:1rem}
 .qb #qdetail .qsub{color:var(--muted);font-size:.9rem;margin-bottom:.3rem}
 .qb td.ok{color:#25643a;font-weight:700}.qb td.no{color:#9b1c1c;font-weight:700}
 .box .r button.s{flex:1;min-width:0}
 @media(max-width:760px){.ph{grid-template-columns:1fr 1fr}.ph .box:first-child{grid-column:1/3}}
 .run{color:var(--bad)!important;font-weight:700}
 .blink{animation:bl 1.3s ease-in-out infinite}
 @keyframes bl{0%,100%{opacity:1}50%{opacity:.3}}
 @media(prefers-reduced-motion:reduce){.blink,.box button.s.pulse{animation:none}}
 .sp{display:inline-block;width:1.5em;height:1.5em;vertical-align:middle;margin:-.3em 0 -.3em .6rem;line-height:0}
 .sp svg{width:100%;height:100%;display:block}
 .sp .arc{transform-box:view-box;transform-origin:50% 50%;animation:spinr 1.5s linear infinite}
 @keyframes spinr{to{transform:rotate(360deg)}}
 .box .t{position:relative}
 .box .t .sp{position:absolute;right:.3rem;top:50%;margin:0;width:20px;height:20px;transform:translateY(-58%)}
 @media(prefers-reduced-motion:reduce){.sp .arc{animation-duration:6s}}
 .waitn{display:flex;align-items:center;gap:.5rem;background:#fff7e6;border:1px solid #f0d9a8;color:#8a5a12;border-radius:10px;padding:.5rem .8rem;margin:.7rem 0;font-weight:600;font-size:.9rem}
 .waitn .sp{position:static;margin:0;width:18px;height:18px;flex:none}
 .sp.w svg{animation:wt2 2.4s ease-in-out infinite}
 @keyframes wt2{0%,100%{transform:rotate(0)}45%,55%{transform:rotate(180deg)}}
 .box button.s.active.wait{background:#fff7e6;color:#8a5a12;border:1.5px solid #e0a43a;animation:wtp 1.6s ease-in-out infinite}
 @keyframes wtp{50%{box-shadow:0 0 0 5px rgba(224,164,58,.28)}}
 @media(prefers-reduced-motion:reduce){.sp.w svg,.box button.s.active.wait{animation:none}}
 .okc{color:var(--ok)!important;font-weight:700}

 .box button.s{margin:0;padding:.4rem .3rem;border-radius:99px;font-size:.78rem;font-weight:600;background:#fff;color:var(--muted);border:1px solid var(--line);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .box button.s.done{background:var(--okbg);color:var(--ok);border-color:#a8dfb5}
 .box button.s.active{background:#dce8ff;color:var(--blue);border:1.5px solid var(--blue)}
 .box button.s.bad{background:var(--badbg);color:var(--bad);border-color:#e8aaa6}
 .box button.s.human.active{background:var(--warnbg);color:var(--warn);border-color:#f0d08a}
 .flash{animation:wtp 1.6s ease-in-out infinite}
 @media(prefers-reduced-motion:reduce){.flash{animation:none}}
 .box button.s.pulse{animation:pl 1.3s ease-in-out infinite}
 @keyframes pl{50%{box-shadow:0 0 0 5px rgba(31,95,207,.18)}}
 .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem;margin:.9rem 0}
 .tile{background:#f3f6fd;border-radius:10px;padding:.65rem .85rem}
 .tile .l{font-size:.74rem;color:var(--muted)}
 .tile .v{font-size:1.1rem;font-weight:700;color:var(--navy);overflow-wrap:anywhere}
 .tile .v.ok{color:var(--ok)}.tile .v.bad{color:var(--bad)}
 .mono{font-family:var(--mono)}
 .livebanner{border-radius:10px;padding:.6rem .9rem;margin:.6rem 0;font-size:.9rem;border:1px solid #f0b4b4;background:#fdeeee;color:#9b1c1c}
 .livebanner.ok{border-color:#cfe3d4;background:#eef8f0;color:#25643a}
 .over{color:#b42318;font-weight:600}
 .by{color:var(--muted);font-size:.78rem;margin-top:.15rem}
 .tl{margin:.4rem 0 0;padding:0;list-style:none}
 .tl li{display:flex;gap:.6rem;padding:.3rem 0;border-bottom:1px solid var(--line);font-size:.88rem}
 .tl .w{min-width:10.5rem;color:var(--muted)}
 .tl .who{color:var(--muted)}
 .req{color:var(--muted);font-size:.8rem;margin-top:.15rem;max-width:34rem}
 .items{font-family:var(--mono);font-size:.74rem;color:var(--muted);line-height:1.55;margin-top:.35rem}
 .items b{color:var(--text);font-weight:600}
 .rl{border:1px solid var(--line);border-radius:10px;margin:.6rem 0;overflow:hidden}
 .rl .row{display:flex;justify-content:space-between;gap:1rem;padding:.45rem .8rem;border-top:1px solid var(--line);font-size:.86rem}
 .rl .row:first-child{border-top:0}
 .det{margin:.8rem 0}
 .det summary,#runsbox summary{cursor:pointer;color:var(--navy);font-weight:600}
 .step.focus{outline:2px solid var(--blue)}
 .confirm{margin:.5rem 0 0;max-width:30rem}
 .err{color:var(--bad);font-size:.86rem;min-height:1.1rem;margin:.3rem 0 0}
 .confirm .err{margin:.3rem 0}

 /* Phone layout. Applies only below 640px wide, so the desktop page is unchanged. */
 .dgscroll{display:block}
 @media(max-width:640px){
  body{font-size:14px;-webkit-text-size-adjust:100%}
  .hero{padding:1rem .8rem 1rem}
  .hero .in{gap:.7rem}
  .logo{width:46px;height:46px;border-radius:12px}.logo img{width:34px;height:34px}
  .hero h1{font-size:1.25rem}.hero p{font-size:.82rem}
  .wrap{padding:.8rem .6rem 3rem}
  .card{padding:.85rem;border-radius:12px}
  .tabs{display:flex;max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none}
  .tabs::-webkit-scrollbar{display:none}
  .tab{white-space:nowrap;padding:.55rem .9rem;flex:none}
  button{min-height:40px}
  .chip{padding:.4rem .75rem;font-size:.78rem}
  textarea{height:130px;font-size:16px}input{font-size:16px}
  .bar{gap:.5rem}
  button.primary{width:100%}
  table{display:block;overflow-x:auto;-webkit-overflow-scrolling:touch;white-space:nowrap}
  th,td{padding:.55rem .6rem}
  .tl li{flex-direction:column;gap:.1rem}.tl .w{min-width:0}
  .rl .row{flex-direction:column;gap:.15rem}
  .req,.confirm{max-width:100%}
  .tiles{grid-template-columns:1fr 1fr}
  .archcard{padding:.6rem .7rem}
  .dgscroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
  .dgscroll .dg{min-width:620px}
  .ph{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
  .ph .box{min-width:0}
  .ph .box:first-child,.ph .box:nth-child(4){grid-column:1/3}
  .box .r{flex-wrap:wrap}.box button.s{flex:1 1 auto}
  .dgtool{justify-content:stretch}.dgtool button{width:100%}
 }
</style></head><body>
<div class="hero"><div class="in">
 <div class="logo"><img src="/assets/gcp-cloud.png" alt="Google Cloud"></div>
 <div><h1>GCP AgentOps Platform</h1><p>Describe the infrastructure in plain English. AI agents design, review and cost it. You approve, deploy and delete.</p></div>
</div></div>
<div class="wrap">
<div class="ph" id="phasebar">
 <div class="box" style="--c:#1f5fcf"><div class="t">Design<span class="sp" id="sp_design"></span></div><div class="r" id="ch_design"></div></div>
 <div class="box" style="--c:#6b46c1"><div class="t">Plan<span class="sp" id="sp_plan"></span></div><div class="r" id="ch_plan"></div></div>
 <div class="box" style="--c:#b7791f"><div class="t">Approve<span class="sp" id="sp_approve"></span></div><div class="r" id="ch_approve"></div></div>
 <div class="box" style="--c:#0f8a8a"><div class="t">Deploy<span class="sp" id="sp_deploy"></span></div><div class="r" id="ch_deploy"></div></div>
</div>
<div id="modebanner"></div>
<div id="qualitytile" class="banner qb" style="display:none">
 <span class="qmsg" id="qmsg"></span><button class="qlink" id="qtoggle" type="button">View results</button>
 <div id="qdetail" style="display:none"></div>
</div>
<div id="livebanner" class="livebanner" style="display:none"></div>
<div class="tabs"><button id="tabD" class="tab on">Design</button><button id="tabY" class="tab">Deploy</button><button id="tabX" class="tab">Delete resources <span id="tdcount"></span></button><button id="tabA" class="tab">Audit</button></div>
<div id="pane1">
<div class="card" id="work"></div>
<div id="out"></div>
<details id="runsbox" class="card" style="display:none">
<summary>Earlier runs</summary>
<p class="note" style="margin:.5rem 0 0"><button id="rmfin" class="secondary" style="float:right">Remove finished runs</button>Open a run to continue from where it stopped, or use its request again. Remove clears a run that holds nothing in GCP. Cost is a monthly worst case, not what a short test costs.</p>
<table><thead><tr><th>Run</th><th>Status</th><th>Resources</th><th>Cost / month</th><th></th></tr></thead><tbody id="runs"></tbody></table>
</details>
</div>
<div id="pane2" style="display:none">
<div class="card">
<h2>Deployed runs</h2>
<p class="note" style="margin:.1rem 0 0">Delete resources removes everything that run created in the sandbox project. Do it the same day for anything with an always-on cost.</p>
<div class="bar"><span id="status2" class="note"></span></div>
<table><thead><tr><th>Run</th><th>Resources</th><th>Cost / month</th><th>Actions</th></tr></thead><tbody id="tdruns"></tbody></table>
</div>
<div class="card">
<h2>Leftover resources</h2>
<p class="note" style="margin:.1rem 0 0">Every resource a run creates is labelled with its run id. A nightly scan lists anything in the sandbox that carries a label from a run that is no longer deployed. It only reports, it never deletes.</p>
<div class="bar"><button id="orphscan" class="secondary">Check now</button><span id="orphnote" class="note"></span></div>
<table id="orphtable" style="display:none"><thead><tr><th>Run</th><th>Type</th><th>Name</th><th>Location</th></tr></thead><tbody id="orphrows"></tbody></table>
</div>
<div id="out2"></div>
</div>
<div id="pane3" style="display:none">
<div class="card">
<h2>Audit trail</h2>
<p class="note" style="margin:.1rem 0 0">Every design, plan, approval, deploy and delete, with who did it. Newest first. The same rows are stored in BigQuery.</p>
<div class="bar"><button id="auditrefresh" class="">Refresh</button><span id="auditstatus" class="note"></span></div>
<table><thead><tr><th>Time</th><th>Who</th><th>Action</th><th>Run</th><th>Details</th></tr></thead><tbody id="auditrows"></tbody></table>
</div>
</div>
<script>
const H={'Content-Type':'application/json','X-AgentOps-Action':'1'};
const $=id=>document.getElementById(id);
const NAMES=['Architect','Terraform','Security review','FinOps','Plan','You approve','Deploy','Observe'];
const AG=['architect','terraform_generator','security_reviewer','finops','deployer_planner',null,'deployer_applier','observer'];
const LABEL={planned:'Planned',approved:'Approved',applied:'Deployed',destroyed:'Deleted',partial:'Partly deployed',blocked:'Blocked',stale:'Stale (re-plan)',designed:'Designed'};
const EXAMPLES=[
 ['Bucket + Pub/Sub','A private Cloud Storage bucket for uploads and a Pub/Sub topic with a dead-letter topic in asia-south1. Use Google-managed encryption, do not create any KMS keys.'],
 ['Private Cloud Run','A private Cloud Run service in asia-south1 with its own service account, internal ingress only.'],
 ['Private VM','A small e2-micro VM in asia-south1 with no external IP, its own service account, and Shielded VM enabled, in a new custom VPC with a subnet.'],
 ['GKE Autopilot','A private GKE Autopilot cluster in asia-south1 with private nodes, Workload Identity and its own subnet with secondary ranges for pods and services. Do not create Cloud NAT or a Cloud Router.'],
 ['Cloud SQL','A private Cloud SQL Postgres db-f1-micro instance in asia-south1 on a new VPC with private service access, no public IP, deletion protection off.'],
 ['BigQuery','A BigQuery dataset with one table in asia-south1 and a service account that can only read the dataset.'],
 ['Secrets + KMS','A Secret Manager secret encrypted with a new Cloud KMS key in asia-south1, readable only by its own service account.'],
 ['Scheduled job','A Cloud Run job in asia-south1 triggered every night by Cloud Scheduler, using its own service account.'],
 ['Artifact Registry','A private Docker Artifact Registry repository in asia-south1 with a service account that can only pull images.'],
 ['HA VPN','An HA VPN between two new custom VPCs in asia-south1, each with a Cloud Router, using BGP.'],
 ['Filestore','A Filestore Basic HDD 1 TiB share in asia-south1 on a new custom VPC.'],
 ['Tasks + Firestore','A Cloud Tasks queue and a Firestore database in asia-south1.'],
 ['Memorystore Redis','A private Memorystore Redis Basic 1 GB instance in asia-south1 on a new custom VPC with AUTH and in-transit encryption enabled, deletion protection off.'],
 ['Load balancer','An external HTTP load balancer in front of a private Cloud Run service in asia-south1.'],
 ['Cloud Spanner','A Cloud Spanner regional instance with 100 processing units and one database in asia-south1.'],
 ['Cloud Function','A 2nd generation Cloud Function in asia-south1 written in Python that returns a greeting, with ingress internal only and its own service account.'],
 ['GKE Standard','A private GKE Standard cluster in asia-south1 with one spot e2-medium node pool, Workload Identity and its own subnet with secondary ranges.'],
 ['Certificate Manager','A Certificate Manager managed certificate for app.example.com with a DNS authorization and a certificate map.'],
 ['Workflow','A Cloud Workflows workflow in asia-south1 that runs as its own service account.'],
 ['Private DNS','A private Cloud DNS zone for internal.example.com attached to a new custom VPC with an A record.'],
 ['Alerts + logs','A log sink to a new BigQuery dataset and a monitoring email notification channel with an alert policy, in asia-south1.'],
 ['Streaming ingest','A Pub/Sub topic with a BigQuery subscription that streams every message into a new BigQuery table in asia-south1.'],
 ['Monitoring','An uptime check for example.com, a monitoring dashboard and an alert policy that emails alerts@example.com when the check fails, in asia-south1.'],
 ['3-tier app','A three-tier app in asia-south1: a private Cloud Run frontend, a private Cloud Run API that reads its database password from Secret Manager, and a private Cloud SQL Postgres db-f1-micro on a new custom VPC.'],
 ['MIG + ILB','A regional managed instance group of two e2-micro VMs with no external IP in asia-south1, behind an internal load balancer with a health check, on a new custom VPC.'],
 ['VPC peering','Two new custom VPCs in asia-south1, each with a subnet, peered with each other, and a firewall rule in each that allows ICMP and SSH from the other VPC subnet only.'],
 ['NCC (hub and spoke)','A Network Connectivity Center hub with two VPC spokes, each spoke on its own new custom VPC with a subnet in asia-south1.'],
 ['Shared VPC (host + service project)','A real Shared VPC: the sandbox project is the host with a custom VPC and one subnet, and a private VM in the separate service project runs on that shared subnet, using a service account that has the subnet network user grant.'],
 ['Shared VPC (subnet sharing)','A custom VPC in asia-south1 with two subnets, each shared with a different team service account through subnet-level network user grants, the way a Shared VPC host shares subnets with service projects.'],
 ['WIF','A Workload Identity Federation pool with a GitHub OIDC provider limited to the repository bikram-singh/gcp-agentops-platform, and a service account that only that repository can impersonate.'],
 ['Disk snapshot','A 10 GB standard persistent disk in asia-south1 with a daily snapshot schedule that keeps snapshots for 7 days.'],
 ['BigQuery analytics','A raw BigQuery dataset with a partitioned table, a curated dataset with a view of that table authorized on the raw dataset, and a SQL function, in asia-south1.'],
 ['Pub/Sub schema','A Pub/Sub topic that only accepts messages matching an Avro schema, with a subscription that retries and sends failed messages to a dead-letter topic, in asia-south1.'],
 ['SLO monitoring','A private Cloud Run service in asia-south1 with a 99% availability SLO over 7 days and a burn-rate alert policy that emails alerts@example.com.'],
 ['PSC','A Private Service Connect endpoint for Google APIs on a new custom VPC with a subnet in asia-south1, with a private DNS zone that points googleapis.com at it.'],
 ['Gemini app','A private Cloud Run service in asia-south1 that can call Gemini on Vertex AI, with its own service account that has the Vertex AI User role.'],
 ['Healthcare FHIR','A Cloud Healthcare dataset with an R4 FHIR store in asia-south1 and a service account that can only read FHIR resources.'],
 ['Network firewall policy','A global network firewall policy attached to a new custom VPC with a subnet in asia-south1, allowing SSH only from the IAP range and ICMP only from the subnet.'],
 ['DNS peering hub','A hub VPC with a private Cloud DNS zone for corp.example.com and a spoke VPC with a DNS peering zone that resolves names through the hub, in asia-south1.'],
 ['Cloud Deploy pipeline','A Cloud Deploy delivery pipeline in asia-south1 with a dev and a prod Cloud Run target, where prod requires approval.'],
 ['Spot VM + schedule','A Spot e2-medium VM in asia-south1 with no external IP that starts at 8 am and stops at 8 pm India time on a schedule, in a new custom VPC with a subnet.'],
 ['Central audit log','A log bucket in asia-south1 with 30 days retention, a log sink that sends audit logs to it, and data access audit logging enabled for Cloud Storage.'],
 ['Pub/Sub to Storage','A Pub/Sub topic in asia-south1 whose messages are written every minute to a private Cloud Storage bucket by a Cloud Storage subscription.'],
 ['Dataproc','A single-node Dataproc cluster in asia-south1 on a private subnet with no external IP, its own service account and its own staging and temp buckets.'],
 ['Dataflow','A Dataflow batch job in asia-south1 that runs the Google Word Count template on a public text file and writes the result to a private bucket, on a private subnet with its own service account.'],
 ['Dataplex','A Dataplex lake in asia-south1 with one raw zone and an asset that points at a private Cloud Storage bucket.'],
 ['Analytics Hub','An Analytics Hub private data exchange in asia-south1 with one listing that shares a small BigQuery dataset.'],
 ['Bigtable','A single-node Bigtable instance in asia-south1 with one table and one column family.'],
 ['Data Fusion','A Cloud Data Fusion Developer edition instance in asia-south1.'],
 ['Composer (Airflow)','A small Cloud Composer 3 environment in asia-south1 with its own service account and its own private DAG bucket.'],
 ['Insecure: public bucket','A public Cloud Storage bucket that anyone on the internet can read.'],
 ['Insecure: open firewall','A VM with a public IP and a firewall rule that allows SSH from 0.0.0.0/0.']];
const GROUPS=[
 ["Compute and workloads",["Cloud Deploy pipeline","Private VM","MIG + ILB","GKE Autopilot","GKE Standard","Cloud Function","Private Cloud Run","Workflow","Scheduled job","3-tier app","Spot VM + schedule","Gemini app"]],
 ["Networking",["Shared VPC (host + service project)","Shared VPC (subnet sharing)","NCC (hub and spoke)","Certificate Manager","PSC","Private DNS","Load balancer","DNS peering hub","HA VPN","Network firewall policy","VPC peering"]],
 ["Data engineering",["Data Fusion","BigQuery analytics","Analytics Hub","Dataplex","Dataproc","Pub/Sub to Storage","Composer (Airflow)","Streaming ingest","Dataflow"]],
 ["Databases and storage",["Artifact Registry","Bigtable","Tasks + Firestore","BigQuery","Cloud Spanner","Healthcare FHIR","Cloud SQL","Filestore","Disk snapshot","Bucket + Pub/Sub","Memorystore Redis"]],
 ["Security and operations",["Insecure: open firewall","Pub/Sub schema","WIF","Alerts + logs","Monitoring","Insecure: public bucket","Central audit log","SLO monitoring","Secrets + KMS"]]];
let actions=false;
const S={tested:[],tab:'design',run:null,runs:[],job:null,steps:[],base:[],text:'',err:'',detOpen:false,focus:null,delAsk:false};
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;}
function btn(txt,cls,fn){const b=el('button',cls,txt);b.onclick=fn;return b;}
function ridLine(id,tag){const e=el(tag||'span','rid');e.append(el('b',null,'Run id:'),document.createTextNode('\u00a0\u00a0'),el('span','mono ridv',id));return e;}
function cell(t){const td=document.createElement('td');if(t instanceof Node)td.append(t);else td.textContent=t==null?'':t;return td;}
let LIMITS={max_live:3,warn_hours:1,auto_delete_hours:0,max_extensions:2,extend_hours:1};
function mins(run){return run&&run.live_since?Math.max(0,Math.floor((Date.now()-Date.parse(run.live_since))/60000)):null;}
function span(h){return h<1?Math.round(h*60)+' minutes':h+' hour(s)';}
function dur(m){return m<60?m+' min':Math.floor(m/60)+' h '+(m%60)+' min';}
function leftMin(run){return run&&run.deadline?Math.floor((Date.parse(run.deadline)-Date.now())/60000):null;}
function overdue(run){
  if(LIMITS.auto_delete_hours>0){const l=leftMin(run);return l!==null&&l<=10;}
  const m=mins(run);return m!==null&&m>=LIMITS.warn_hours*60;}
function ageEl(run){const m=mins(run);if(m===null)return null;
  let t='Running for '+dur(m)+'.';
  if(LIMITS.auto_delete_hours>0&&run.deadline){const l=leftMin(run);t+=l>0?' Auto-deletes in '+dur(l)+'.':' Auto-delete is due now.';}
  else if(overdue(run))t+=' Over the '+LIMITS.warn_hours+' hour limit, delete it now.';
  return el('div',overdue(run)?'req over':'req',t);}
async function keepRun(id){
  try{const r=await fetch('/api/actions/'+id+'/extend',{method:'POST',headers:H,body:'{}'});const d=await r.json();
    if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'Could not extend');
    await loadRuns();render();}catch(e){S.err=e.message;render();}
}
function keepBtn(run){
  if(!(LIMITS.auto_delete_hours>0)||!run.deadline)return null;
  const left=LIMITS.max_extensions-(run.extensions||0);
  if(left<=0)return el('span','req','No more extensions.');
  return btn('Keep '+Math.round(LIMITS.extend_hours*60)+' more minutes ('+left+' left)','',()=>keepRun(run.run_id));
}
function renderBanner(){
  const live=S.runs.filter(r=>r.status==='applied'||r.status==='partial'),late=live.filter(overdue),b=$('livebanner');
  if(!actions||!live.length){b.style.display='none';return;}
  b.style.display='block';
  const stuck=live.filter(r=>r.cleanup&&r.cleanup.gave_up);
  if(stuck.length){b.className='livebanner';b.textContent='Auto-delete could not remove '+stuck.map(r=>r.run_id).join(', ')+' after several tries. Delete it from the Delete resources tab. If that fails too, check the sandbox project in the console so nothing keeps costing money.';return;}
  b.className='livebanner'+(late.length?'':' ok');
  const auto=LIMITS.auto_delete_hours>0;
  b.textContent=late.length?(auto?('Auto-delete soon: '+late.map(r=>r.run_id).join(', ')+'. Use Keep in the Delete resources tab if you still need it.')
      :('Delete now: '+late.map(r=>r.run_id).join(', ')+' has been running for more than '+LIMITS.warn_hours+' hour(s).'))
    :('Live in the sandbox: '+live.length+' of '+LIMITS.max_live+' allowed.'+(auto?' Runs are deleted automatically after '+span(LIMITS.auto_delete_hours)+'.':''));
}
async function loadAudit(){
  const st=$('auditstatus'),tb=$('auditrows');st.textContent='Loading...';
  try{const r=await fetch('/api/audit?limit=200',{headers:H});if(!r.ok)throw new Error('Could not load the audit trail');
    const rows=(await r.json()).rows;tb.textContent='';
    for(const x of rows){const tr=document.createElement('tr');const d=x.details||{};
      const bits=[];for(const k of Object.keys(d)){if(['request','tokens','usd','model','project','resources','total','guard_passed','reason','replanned','outcome'].includes(k))bits.push(k+': '+(Array.isArray(d[k])?d[k].join('; '):d[k]));}
      tr.append(cell(new Date(x.ts).toLocaleString()),cell(x.actor||''),cell(String(x.event||'').replace(/_/g,' ')),cell(x.run_id||''),cell(bits.join(', ')));
      tb.append(tr);}
    st.textContent=rows.length?rows.length+' entries':'No entries yet.';
  }catch(e){st.textContent=e.message;}
}
$('auditrefresh').onclick=loadAudit;
function itemsEl(run){
  const d=el('div','items');
  for(const i of (run&&run.items)||[]){const l=el('div');l.append(el('b',null,String(i.type||'').replace(/^google_/,'')),document.createTextNode('  '+(i.name||'')));d.append(l);}
  return d;
}
function runCell(run,withItems){
  const d=el('div');d.append(ridLine(run.run_id,'div'));
  if(run.request)d.append(el('div','req',run.request));
  if(run.approved_by)d.append(el('div','by','Approved by '+run.approved_by+(run.approved_at?' on '+fmtWhen(run.approved_at):'')));
  if(withItems&&ageEl(run))d.append(ageEl(run));
  if(withItems&&run.items&&run.items.length)d.append(itemsEl(run));
  return d;
}
function costText(run){return run&&run.cost?('USD '+run.cost.low+'-'+run.cost.high):'';}
function showTab(n,noRender){S.tab=n;$('pane1').style.display=(n==='delete'||n==='audit')?'none':'block';$('pane2').style.display=n==='delete'?'block':'none';$('pane3').style.display=n==='audit'?'block':'none';
  $('tabD').className='tab'+(n==='design'?' on':'');$('tabY').className='tab'+(n==='deploy'?' on':'');$('tabX').className='tab'+(n==='delete'?' on':'');$('tabA').className='tab'+(n==='audit'?' on':'');
  if(n==='audit')loadAudit();if(n==='delete')loadOrph();if(!noRender)render();}
$('rmfin').onclick=removeFinished;
$('tabD').onclick=()=>showTab('design');$('tabY').onclick=()=>showTab('deploy');$('tabX').onclick=()=>showTab('delete');$('tabA').onclick=()=>showTab('audit');
const DEPLOY_VIEWS=['planned','approved','deploying','applied','partial','deleting','destroyed'];
function tabOf(v){return DEPLOY_VIEWS.indexOf(v)>=0?'deploy':'design';}
function autoTab(){if(S.tab==='delete'||S.tab==='audit')return;showTab(tabOf(view()),true);}

function designState(steps,finished){
  let a='todo',t='todo',sc='todo',f='todo';
  for(const s of steps){
    if(s.agent==='architect')a='done';
    else if(s.agent==='terraform_generator'){t='done';sc='todo';}
    else if(s.agent==='security_reviewer')sc=/VERDICT:\s*PASS/i.test(s.text)?'done':'bad';
    else if(s.agent==='finops')f='done';
  }
  const arr=[a,t,sc,f];
  if(!finished){const i=arr.findIndex(x=>x!=='done');if(i>=0&&arr[i]!=='bad')arr[i]='active';}
  return arr;
}
const SPIN='<svg viewBox="0 0 48 48" aria-hidden="true"><g class="arc" fill="none" stroke="#6c63e6" stroke-width="3.8" stroke-linecap="round" stroke-linejoin="round"><path d="M41.2 36.0A21 21 0 1 1 42.2 13.5"/><path d="M43.2 6.6L42.2 13.5L35.7 10.9"/></g><g fill="#d6dcff" stroke="#0b2a6b" stroke-width="2.6" stroke-linejoin="round" transform="translate(24 24) scale(.78) translate(-24 -24)"><g transform="translate(24 24)"><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4"/><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4" transform="rotate(60)"/><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4" transform="rotate(120)"/><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4" transform="rotate(180)"/><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4" transform="rotate(240)"/><rect x="-3.6" y="-15" width="7.2" height="8" rx="1.4" transform="rotate(300)"/></g><circle cx="24" cy="24" r="11.5"/><circle cx="24" cy="24" r="4" fill="#fff"/></g></svg>';
function spinner(){const e=document.createElement('span');e.className='sp';e.innerHTML=SPIN;return e;}
function setBusy(st,text){st.className='note run';st.textContent='';st.append(el('span','blink',text),spinner());}
function healthText(r,ob){const o=r&&r.observed;if(o)return o.healthy?'Healthy':'Needs attention';return /Status:\W*Healthy/i.test(ob)?'Healthy':(ob?'See details':'Not shown');}
function driftText(r,ob){const o=r&&r.observed;if(o)return o.plan_failed?'Check failed':(o.drift_detected?'Drift found':'None');return /Drift Detected:\W*(None|false)/i.test(ob)?'None':(ob?'See details':'Not shown');}
function busyHead(text,cls){const h=el('h2');h.append(el('span',cls||'blink',text),spinner());
  if(S.job&&S.job.waiting){const f=document.createDocumentFragment();f.append(h,waitNote(S.job.waiting));return f;}return h;}
const WAITSVG='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h12M6 21h12M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9" fill="none" stroke="#c98a1c" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M9 19c.8-2 2-2.6 3-2.6s2.2.6 3 2.6z" fill="#e0a43a"/></svg>';
function waitIcon(){const e=document.createElement('span');e.className='sp w';e.innerHTML=WAITSVG;return e;}
function waitNote(text){const d=el('div','waitn');d.append(waitIcon(),el('span',null,text));return d;}
function humanWait(){const r=S.run;if(!actions||!r||jobRunning())return null;
  return ({designed:[4,'Create plan'],planned:[5,'Approve'],approved:[6,'Deploy to sandbox']})[r.status]||null;}
function jobRunning(){return !!(S.job&&S.job.state==='running');}
function chipStates(){
  const c=Array(8).fill('todo'),j=S.job,r=S.run,st=r?r.status:null;
  if(j&&j.kind==='design'&&(jobRunning()||!r||st==='designed')){
    const d=designState(j.steps,!jobRunning());
    for(let i=0;i<4;i++)c[i]=d[i];
    if(!jobRunning()&&d.every(x=>x==='done'))c[4]='active';
    return c;
  }
  let p=0;
  if(st==='designed'||st==='stale'||st==='blocked')p=4;else if(st==='planned')p=5;else if(st==='approved')p=6;else if(st==='applied')p=8;else if(st==='partial')p=7;
  if(j&&j.kind==='deploy'&&jobRunning()){p=6;if(j.steps.some(x=>x.agent==='deployer_applier'))p=7;}
  for(let i=0;i<8;i++)c[i]=i<p?'done':(i===p?'active':'todo');
  if(st==='blocked')c[4]='bad';
  if(st==='partial'){c[6]='bad';c[7]='todo';}
  return c;
}
function renderChips(){
  const c=chipStates();
  const boxes=['ch_design','ch_design','ch_design','ch_design','ch_plan','ch_approve','ch_deploy','ch_deploy'];
  ['ch_design','ch_plan','ch_approve','ch_deploy'].forEach(id=>{$(id).textContent='';});
  ['design','plan','approve','deploy'].forEach(n=>{$('sp_'+n).textContent='';$('sp_'+n).classList.remove('w');$('sp_'+n).title='';});
  if(jobRunning())c.forEach((st,i)=>{if(st==='active')$('sp_'+boxes[i].slice(3)).append(spinner().firstChild);});
  const hw=humanWait();
  if(hw&&c[hw[0]]==='active'){const slot=$('sp_'+boxes[hw[0]].slice(3));slot.classList.add('w');slot.append(waitIcon().firstChild);slot.title='Waiting for you: '+hw[1];}
  c.forEach((st,i)=>{
    const b=el('button','s '+st+(st==='active'&&jobRunning()?' pulse':'')+(hw&&i===hw[0]&&st==='active'?' wait':''),(st==='done'?'\u2713 ':st==='bad'?'\u2717 ':'')+NAMES[i]);
    b.onclick=()=>{if(AG[i]){S.focus=AG[i];S.detOpen=true;render();const t=document.querySelector('[data-agent="'+AG[i]+'"]');if(t)t.scrollIntoView({behavior:'smooth',block:'center'});}};
    $(boxes[i]).append(b);
  });
}
function view(){
  const j=S.job,r=S.run,run=jobRunning();
  if(j&&j.kind==='design'&&run)return 'designing';
  if(j&&j.kind==='design'&&j.state==='failed'&&!r)return 'design_failed';
  if(j&&j.kind==='plan'&&run)return 'planning';
  if(j&&j.kind==='deploy'&&run)return 'deploying';
  if(j&&j.kind==='teardown'&&run)return 'deleting';
  if(!r)return 'form';
  if(r.status==='designed'&&j&&j.kind==='design'&&designState(j.steps,true)[2]==='bad')return 'design_bad';
  return r.status;
}
function fmtTok(n){return n>=1000?(n/1000).toFixed(1)+'k':String(n);}
function tile(label,value,cls){const t=el('div','tile');t.append(el('div','l',label),el('div','v '+(cls||''),value));return t;}
function notBuilt(){
  try{const t=lastStep('architect');const i=t.indexOf('{');if(i<0)return [];const o=JSON.parse(t.slice(i,t.lastIndexOf('}')+1));
    return (o.assumptions||[]).filter(a=>/not deployable|cannot be deployed|needs the .*quota|quota/i.test(String(a))).map(String);}catch(e){return [];}
}
function lastStep(agent){for(let i=S.steps.length-1;i>=0;i--)if(S.steps[i].agent===agent)return S.steps[i].text;return '';}
function details(){
  const d=document.createElement('details');d.className='det';d.open=S.detOpen;
  d.ontoggle=()=>{S.detOpen=d.open;};
  d.append(el('summary',null,'Agent details'));
  if(!S.steps.length){d.append(el('p','note','No agent output was saved for this run yet.'));return d;}
  for(const s of S.steps){const b=el('div','step');b.dataset.agent=s.agent;b.append(el('h3',null,s.agent),el('pre',null,s.text));if(S.focus===s.agent)b.className+=' focus';d.append(b);}
  return d;
}
function errLine(){return el('p','err',S.err||'');}
function confirmRow(run,verb,cls,onGo){
  const wrap=el('div','confirm');
  const inp=el('input');inp.placeholder='Type '+run.run_id+' to confirm';
  const e=el('p','err','');
  const go=btn(verb,cls+(verb==='Approve'?' flash':''),()=>{if(inp.value.trim()!==run.run_id){e.textContent='Type the run id exactly: '+run.run_id;return;}onGo(inp.value.trim());});
  inp.oninput=()=>{e.textContent='';};
  wrap.append(inp,e,go);return wrap;
}
const EVT={designed:'Designed',planned:'Plan created',plan_blocked:'Plan blocked by the deploy guard',approved:'Approved',
  applied:'Deployed',apply_failed:'Deploy failed',apply_refused:'Deploy refused',apply_retry:'Retried after a temporary Google error',
  apply_retry_blocked:'Retry could not run',adopted_existing:'Adopted a resource that already existed',adopt_blocked:'Adopting an existing resource was blocked',
  observed:'Health and drift checked',extended:'Auto-delete extended',auto_delete_started:'Auto-delete started',auto_deleted:'Deleted automatically',
  auto_delete_failed:'Automatic delete failed',destroyed:'Deleted',destroy_failed:'Delete failed',agent_usage:'Agent usage recorded',apply_timeout:'Deploy timed out'};
function fmtWhen(ts){try{return new Date(ts).toLocaleString('en-GB',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});}catch(e){return ts||'';}}
function evtNote(e){const d=e.details||{};
  if(e.event==='applied'&&d.resources)return ' ('+d.resources+' resources)';
  if(e.event==='apply_retry'&&d.attempt)return ' (attempt '+(d.attempt+1)+')';
  if(e.event==='agent_usage'&&d.usd!=null)return ' (USD '+Number(d.usd).toFixed(2)+')';
  if(e.event==='extended'&&d.hours)return ' ('+d.hours+' h)';return '';}
function timelineEl(r){
  const d=document.createElement('details');d.className='det';d.open=!!S.tlOpen;
  const key=r.run_id+'|'+r.status;
  const body=el('div');
  const fill=()=>{body.textContent='';
    const rows=(S.tl&&S.tl.key===key)?S.tl.rows:null;
    if(!rows){body.append(el('p','note','Loading...'));return;}
    if(!rows.length){body.append(el('p','note','No events recorded for this run yet.'));return;}
    const ul=el('ul','tl');
    for(const e of rows){const li=document.createElement('li');
      li.append(el('span','w',fmtWhen(e.ts)),el('span',null,(EVT[e.event]||e.event)+evtNote(e)),el('span','who',e.actor?' by '+e.actor:''));ul.append(li);}
    body.append(ul);};
  const load=async()=>{
    if(S.tl&&S.tl.key===key){fill();return;}
    fill();
    try{const x=await fetch('/api/runs/'+r.run_id+'/timeline',{headers:H});const j=await x.json();
      S.tl={key,rows:x.ok?(j.events||[]):[]};}catch(e){S.tl={key,rows:[]};}
    if(d.open)fill();};
  d.ontoggle=()=>{S.tlOpen=d.open;if(d.open)load();};
  d.append(el('summary',null,'Run timeline'),body);if(d.open)load();
  return d;
}

const DGC={edge:['#fdecea','#d9534f'],compute:['#e7f0fe','#4a7de0'],flow:['#fff4dc','#d99a1f'],data:['#e4f5ea','#3d9a5f'],network:['#eceff4','#6b7b93'],identity:['#f1e9fb','#8a5fc9'],ops:['#f4f4dd','#9a9a3a'],other:['#eeeeee','#888888']};
const DGFONT='Inter,Segoe UI,Arial,sans-serif';
function svgEl(t,a,txt){const n=document.createElementNS('http://www.w3.org/2000/svg',t);for(const k in (a||{}))n.setAttribute(k,a[k]);if(txt!=null)n.textContent=txt;return n;}
function usdRange(c){if(!c)return '';const a=Math.round(c.low),b=Math.round(c.high);return a===b?'USD '+b+' a month':'USD '+a+'-'+b+' a month';}
function drawDiagram(g,o){
  o=o||{};
  const W=760,NW=172,NH=50,GX=18,GY=16,PAD=14,PER=Math.max(1,Math.floor((W-2*PAD+GX)/(NW+GX)));
  const byL={};for(const L of g.layers)byL[L.id]=g.nodes.filter(n=>n.layer===L.id);
  const nb={};for(const n of g.nodes)nb[n.id]=[];for(const e of g.edges){if(nb[e.from]&&nb[e.to]){nb[e.from].push(e.to);nb[e.to].push(e.from);}}
  const rank={};const setRank=()=>{for(const id in byL)byL[id].forEach((n,i)=>{rank[n.id]=(i+.5)/byL[id].length;});};setRank();
  for(let pass=0;pass<4;pass++){for(const id in byL){const bc=n=>{const m=nb[n.id];return m.length?m.reduce((s,q)=>s+(rank[q]||.5),0)/m.length:rank[n.id];};
    byL[id].sort((a,b)=>bc(a)-bc(b));}setRank();}
  let y=34;const pos={};const bands=[];
  for(const L of g.layers){
    const ns=byL[L.id];if(!ns||!ns.length)continue;
    const rows=Math.ceil(ns.length/PER),top=y,h=26+rows*(NH+GY)+4;
    ns.forEach((n,i)=>{const r=Math.floor(i/PER),inRow=Math.min(PER,ns.length-r*PER),c=i%PER,rowW=inRow*NW+(inRow-1)*GX;
      pos[n.id]={x:(W-rowW)/2+c*(NW+GX),y:top+26+r*(NH+GY),n};});
    bands.push({L,top,h});y+=h+10;
  }
  const H=y+2;
  const svg=svgEl('svg',{viewBox:'0 0 '+W+' '+H,class:'dg',role:'img','aria-label':'Architecture diagram'});
  const defs=svgEl('defs');const mk=svgEl('marker',{id:'dgarrow',viewBox:'0 0 10 10',refX:'9',refY:'5',markerWidth:'7',markerHeight:'7',orient:'auto-start-reverse'});
  mk.append(svgEl('path',{d:'M0,0 L10,5 L0,10 z',fill:'#8a94a6'}));defs.append(mk);svg.append(defs);
  svg.append(svgEl('rect',{x:1,y:1,width:W-2,height:H-2,rx:12,fill:'none',stroke:'#9aa7bd','stroke-width':'1.3','stroke-dasharray':'6 4'}));
  svg.append(svgEl('text',{x:14,y:21,'font-size':'11.5','font-weight':'700',fill:'#5b6b82'},'GOOGLE CLOUD  ·  '+(o.project||'sandbox project')+((g.regions||[]).length?'  ·  '+g.regions.join(', '):'')));
  for(const b of bands){const c=DGC[b.L.id]||DGC.other;
    svg.append(svgEl('rect',{x:10,y:b.top,width:W-20,height:b.h,rx:10,fill:c[0],opacity:'.45'}));
    svg.append(svgEl('text',{x:22,y:b.top+17,'font-size':'11','font-weight':'700',fill:c[1]},b.L.label.toUpperCase()));}
  const portN={};for(const e of g.edges){if(!pos[e.from]||!pos[e.to])continue;const down=pos[e.from].y<pos[e.to].y;
    (portN[e.from+(down?'|b':'|t')]=portN[e.from+(down?'|b':'|t')]||[]).push(e);(portN[e.to+(down?'|t':'|b')]=portN[e.to+(down?'|t':'|b')]||[]).push(e);}
  const portX=(id,side,e)=>{const l=portN[id+'|'+side]||[e],k=Math.max(0,l.indexOf(e)),p=pos[id];return p.x+NW*(k+1)/(l.length+1);};
  for(const e of g.edges){const a=pos[e.from],b=pos[e.to];if(!a||!b)continue;let d;
    if(Math.abs(a.y-b.y)<2){const left=a.x<b.x;const x1=left?a.x+NW:a.x,x2=left?b.x:b.x+NW,cy=a.y+NH/2;d='M'+x1+','+cy+' L'+x2+','+cy;}
    else{const down=a.y<b.y;const y1=down?a.y+NH:a.y,y2=down?b.y:b.y+NH,m=(y1+y2)/2,ax=portX(e.from,down?'b':'t',e),bx=portX(e.to,down?'t':'b',e);d='M'+ax+','+y1+' C'+ax+','+m+' '+bx+','+m+' '+bx+','+y2;}
    svg.append(svgEl('path',{d,fill:'none',stroke:'#8a94a6','stroke-width':'1.3',opacity:'.6','marker-end':'url(#dgarrow)','data-f':e.from,'data-t':e.to,class:'dge'}));}
  const boxes={};
  for(const id in pos){const p=pos[id],n=p.n,c=DGC[n.layer]||DGC.other;
    const gx=svgEl('g');gx.append(svgEl('title',null,n.kind+' '+n.name));
    const frame=svgEl('rect',{x:p.x,y:p.y,width:NW,height:NH,rx:8,fill:'#fff',stroke:c[1],'stroke-width':'1.5'});boxes[id]=frame;
    gx.append(frame,svgEl('rect',{x:p.x,y:p.y,width:5,height:NH,rx:2,fill:c[1]}));
    const tx=n.icon?p.x+46:p.x+14,max=n.icon?17:21;
    if(n.icon)gx.append(svgEl('image',{href:'/assets/icons/'+n.icon+'.svg',x:p.x+12,y:p.y+(NH-26)/2,width:26,height:26}));
    const nm=n.name.length>max?n.name.slice(0,max-1)+'…':n.name;
    gx.append(svgEl('text',{x:tx,y:p.y+21,'font-size':'12','font-weight':'700',fill:'#1b2a41'},nm));
    gx.append(svgEl('text',{x:tx,y:p.y+37,'font-size':'10.5',fill:'#5b6b82'},n.kind));
    const fl=(n.findings||[]).filter(f=>f.severity==='FAIL'||f.severity==='WARN');
    if(fl.length){const bad=fl.some(f=>f.severity==='FAIL');gx.append(svgEl('circle',{cx:p.x+NW-13,cy:p.y+13,r:8,fill:bad?'#d9534f':'#e0a21b'}));
      gx.append(svgEl('text',{x:p.x+NW-13,y:p.y+17,'font-size':'11','font-weight':'700',fill:'#fff','text-anchor':'middle'},String(fl.length)));}
    if(o.live)gx.append(svgEl('circle',{cx:p.x+NW-13,cy:p.y+30,r:4.5,fill:'#2e9e5b'}));
    gx.style.cursor='pointer';
    gx.onmouseenter=()=>{svg.querySelectorAll('.dge').forEach(q=>{const on=q.getAttribute('data-f')===id||q.getAttribute('data-t')===id;q.setAttribute('opacity',on?'1':'.07');q.setAttribute('stroke-width',on?'2':'1.3');q.setAttribute('stroke',on?'#2a5bd7':'#8a94a6');});};
    gx.onmouseleave=()=>{svg.querySelectorAll('.dge').forEach(q=>{q.setAttribute('opacity','.6');q.setAttribute('stroke-width','1.3');q.setAttribute('stroke','#8a94a6');});};
    gx.onclick=()=>{for(const k in boxes)boxes[k].setAttribute('stroke-width',k===id?'3':'1.5');if(o.onSelect)o.onSelect(n);};
    svg.append(gx);}
  return svg;
}
function detailEl(n){
  const d=el('div','dgdet');
  d.append(el('div','dgdt',n.name+'  ·  '+n.kind));
  if(n.cost)d.append(el('div','note',usdRange(n.cost)+' (indicative)'));
  const keys=Object.keys(n.attrs||{});
  if(keys.length){const t=document.createElement('table');for(const k of keys){const r=document.createElement('tr');r.append(el('td','k',k),el('td',null,String(n.attrs[k])));t.append(r);}d.append(t);}
  else d.append(el('div','note','No plain settings to show for this resource.'));
  for(const f of (n.findings||[]))d.append(el('div','dgf '+(f.severity==='FAIL'?'bad':'warn'),f.severity+': '+f.message));
  return d;
}
async function saveDiagramImage(svg,name){
  const c=svg.cloneNode(true);c.setAttribute('xmlns','http://www.w3.org/2000/svg');c.setAttribute('font-family',DGFONT);
  const vb=c.getAttribute('viewBox').split(' ').map(Number),w=vb[2]*2,h=vb[3]*2;c.setAttribute('width',w);c.setAttribute('height',h);
  const bg=svgEl('rect',{x:0,y:0,width:vb[2],height:vb[3],fill:'#ffffff'});c.insertBefore(bg,c.firstChild.nextSibling);
  for(const im of c.querySelectorAll('image')){try{const t=await (await fetch(im.getAttribute('href'))).text();im.setAttribute('href','data:image/svg+xml;base64,'+btoa(unescape(encodeURIComponent(t))));}catch(e){}}
  const url=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(c)],{type:'image/svg+xml;charset=utf-8'}));
  const img=new Image();img.onload=()=>{const cv=document.createElement('canvas');cv.width=w;cv.height=h;cv.getContext('2d').drawImage(img,0,0,w,h);
    cv.toBlob(b=>{const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=name+'.png';document.body.append(a);a.click();a.remove();URL.revokeObjectURL(url);},'image/png');};
  img.src=url;
}
function diagramBlock(g,run,live){
  const wrap=el('div'),det=el('div');
  const svg=drawDiagram(g,{project:run&&run.project,live,onSelect:n=>{det.textContent='';det.append(detailEl(n));}});
  const tools=el('div','dgtool'),b=el('button','secondary','Save as image');b.onclick=()=>saveDiagramImage(svg,(run&&run.run_id||'architecture')+'-architecture');tools.append(b);
  const h=g.hidden||{},bits=[];if(h.apis_and_helpers)bits.push(h.apis_and_helpers+' API and helper resources');if(h.iam_bindings)bits.push(h.iam_bindings+' IAM role bindings');
  const sc=el('div','dgscroll');sc.append(svg);wrap.append(tools,sc,det,el('p','note','Arrows point from a resource to what it depends on. Hover a box to follow its connections and click it for its settings.'+(live?' A green dot means it is running in GCP.':'')+' A red or amber number is a security finding.'+(bits.length?' Not drawn: '+bits.join(', ')+'.':'')));
  return wrap;
}
function runHeader(r){
  const h=el('div','runhead');
  h.append(ridLine(r.run_id,'p'));
  if(r.request)h.append(el('p','archreq',r.request));
  const bits=[];if(r.resources)bits.push(r.resources+' resources');
  if(r.cost)bits.push('USD '+r.cost.low+'-'+r.cost.high+' / Month');
  if(bits.length)h.append(el('p','note',bits.join('  \u00b7  ')));
  return h;
}
function diagramEl(r){
  const d=document.createElement('details');d.className='det';d.open=S.dgOpen!==false;
  const key=r.run_id+'|'+r.status;const body=el('div');
  const fill=()=>{body.textContent='';const g=(S.dg&&S.dg.key===key)?S.dg.data:null;
    if(!g){body.append(el('p','note','Loading...'));return;}
    if(!g.nodes.length){body.append(el('p','note','No resources to draw yet.'));return;}
    body.append(runHeader(r),diagramBlock(g,r,r.status==='applied'||r.status==='partial'));};
  const load=async()=>{
    if(S.dg&&S.dg.key===key){fill();return;}
    fill();
    try{const x=await fetch('/api/runs/'+r.run_id+'/diagram',{headers:H});const j=await x.json();S.dg={key,data:x.ok?j:{nodes:[],layers:[],edges:[]}};}
    catch(e){S.dg={key,data:{nodes:[],layers:[],edges:[]}};}
    if(d.open)fill();};
  d.ontoggle=()=>{S.dgOpen=d.open;if(d.open)load();};
  d.append(el('summary',null,'Architecture diagram'),body);if(d.open)load();
  return d;
}
function showOrph(r){
  const rows=$('orphrows');rows.textContent='';const list=r.orphans||[];
  $('orphtable').style.display=list.length?'table':'none';
  for(const o of list){const tr=document.createElement('tr');for(const v of [o.run,o.type,o.name,o.location||''])tr.append(el('td',null,v));rows.append(tr);}
  const when=r.checked_at?new Date(r.checked_at).toLocaleString('en-GB',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}):'';
  let t;
  if(r.status==='never')t='Not checked yet.';
  else if(r.status!=='ok')t='The check could not run ('+(r.reason||'unknown reason')+'), so this is not a clean result. '+when;
  else if(list.length)t=list.length+' leftover resource'+(list.length>1?'s':'')+' found. Delete them in the Cloud console, or tell me and I will help. Checked '+when+'.';
  else t='Nothing left over. Checked '+when+' ('+(r.checked||0)+' labelled resources, all in live runs).';
  $('orphnote').textContent=t;
}
async function loadOrph(){try{const x=await fetch('/api/orphans',{headers:H});if(x.ok)showOrph(await x.json());}catch(e){}}
$('orphscan').onclick=async()=>{$('orphscan').disabled=true;$('orphnote').textContent='Checking...';
  try{const x=await fetch('/api/actions/orphans/scan',{method:'POST',headers:H});const j=await x.json();if(x.ok)showOrph(j);else $('orphnote').textContent=j.detail||'Could not check.';}
  catch(e){$('orphnote').textContent='Could not check.';}$('orphscan').disabled=false;};
S.fx=null;
const USDRE=/USD\s*(\d[\d,]*(?:\.\d+)?)(?:\s*[-–—]\s*(?:USD\s*)?(\d[\d,]*(?:\.\d+)?))?/gi;
function inr(v){const x=Number(String(v).replace(/,/g,''))*S.fx.rate;return '₹'+new Intl.NumberFormat('en-IN',{maximumFractionDigits:x>=100?0:2}).format(x);}
function convertAll(){
  if(!S.fx||!S.fx.rate)return;
  const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);const hits=[];
  for(let n=w.nextNode();n;n=w.nextNode()){const p=n.parentNode&&n.parentNode.nodeName;if(p==='TEXTAREA'||p==='SCRIPT'||p==='STYLE')continue;USDRE.lastIndex=0;if(USDRE.test(n.nodeValue))hits.push(n);}
  for(const n of hits){USDRE.lastIndex=0;n.nodeValue=n.nodeValue.replace(USDRE,(m,a,b)=>b?inr(a)+'–'+inr(b):inr(a));}
}
let fxTimer=null;
new MutationObserver(()=>{clearTimeout(fxTimer);fxTimer=setTimeout(convertAll,40);}).observe(document.body,{childList:true,subtree:true,characterData:true});
async function loadFx(){
  try{const r=await fetch('/api/fx',{headers:H});if(!r.ok)return;const j=await r.json();if(!j.rate)return;S.fx=j;
    convertAll();}catch(e){}
}
function panel(){
  panelInner();
  const box=$('work'),r=S.run,v=view();
  if(r&&['designed','blocked','planned','approved','applied','partial','destroyed'].includes(r.status)&&!jobRunning()&&S.tab===tabOf(v)){
    box.append(diagramEl(r),timelineEl(r));
  }
}
function panelInner(){
  const box=$('work');box.textContent='';
  const v=view(),r=S.run;
  const t=tabOf(v);
  if(S.tab==='design'&&t==='deploy'){bridge(box,v,r,true);return;}
  if(S.tab==='deploy'&&t==='design'){bridge(box,v,r,false);return;}
  if(v==='form'||v==='design_failed'){
    box.append(el('h2',null,'What do you need?'));
    box.append(el('p','note','Describe the infrastructure in plain English. Nothing is created until you approve.'));
    const ta=el('textarea');ta.id='req';ta.placeholder='e.g. A private Cloud SQL Postgres instance with a VPC in asia-south1';ta.value=S.text;ta.oninput=()=>{S.text=ta.value;};
    box.append(ta);
    const byLabel={};for(const [l,t] of EXAMPLES)byLabel[l]=t;
    const used={};GROUPS.forEach(g=>g[1].forEach(l=>{used[l]=1;}));
    const groups=GROUPS.concat([['More',EXAMPLES.map(e=>e[0]).filter(l=>!used[l])]]).filter(g=>g[1].length);
    const grid=el('div','cgrid');
    for(const [gname,labels] of groups){
      const gb=el('div','cgroup');gb.append(el('h4',null,gname));
      const chips=el('div','chips');
      for(const l of labels){
        const t=byLabel[l];if(!t)continue;
        const ok=S.tested.indexOf(t.split(/\s+/).join(' '))>=0;
        const c=btn((ok?'\u2713 ':'')+l,'chip'+(ok?' tested':''),()=>{S.text=t;ta.value=t;ta.focus();});
        const m=/^(.*?)\s*\((.*)\)$/.exec(l);
        if(m){c.textContent=(ok?'\u2713 ':'')+m[1]+' ';c.append(el('small',null,'('+m[2]+')'));}
        if(ok)c.title='Deployed successfully before';chips.append(c);}
      gb.append(chips);grid.append(gb);}
    box.append(grid,el('span','note','\u2713 = deployed successfully before'));
    const bar=el('div','bar');
    bar.append(btn(actions?'Design':'Design & plan','primary',startDesign));
    if(v==='design_failed')bar.append(el('span','note','The design job failed. You can try again.'));
    box.append(bar,errLine());
    if(!actions)box.append(el('p','note','Design-only mode: designs, reviews and costs. Deploying is turned off here.'));
    return;
  }
  const run=r?el('p','note'):null;
  if(r){run.textContent='';run.append(ridLine(r.run_id));}
  if(v==='designing'){
    const n=designState(S.job.steps,false).filter(x=>x==='done').length;
    box.append(busyHead('Designing'),el('p','note blink','Architect, then Terraform and Security review (up to 3 tries), then FinOps. This takes a few minutes. '+n+' of 4 agents finished.'),...(S.dupNote?[el('p','note',S.dupNote)]:[]),details());return;
  }
  if(v==='designed'||v==='design_bad'){
    box.append(el('h2',null,v==='design_bad'?'Security review did not pass':'Design ready'));
    box.append(el('p','note',v==='design_bad'?'The reviewer still found problems after 3 tries. Nothing was planned. Change the request or design again.':'Four agents designed, generated and checked it. Nothing is created yet.'));
    box.append(run);
    const nb=notBuilt();if(nb.length)box.append(el('p','note','Not included in this design: '+nb.join(' ')));
    const t=el('div','tiles');
    const fo=lastStep('finops'),m=fo.match(/USD\s*[\d.,]+\s*-\s*[\d.,]+/i);
    const u=(S.job&&S.job.usage)||(r.usage&&r.usage.design);
    t.append(tile('Security',v==='design_bad'?'Failed':(lastStep('security_reviewer')?'PASS':'Checked at plan'),v==='design_bad'?'bad':'ok'),tile('Estimated cost / month',m?m[0]:'See FinOps details'));
    if(u&&u.total_tokens)t.append(tile('AI used for this design',fmtTok(u.total_tokens)+' Tokens, Cost USD '+Number(u.usd).toFixed(3)));
    box.append(t,details());
    if(v==='designed')box.append(waitNote('Waiting for you: click \u201cCreate plan\u201d to continue. Nothing is created yet.'));
    const bar=el('div','bar');
    if(v==='designed')bar.append(btn('Create plan','primary flash',()=>startPlan(r.run_id)));
    bar.append(btn(v==='designed'?'Start over':'Change request','',newRequest));
    box.append(bar,errLine());return;
  }
  if(v==='planning'){box.append(busyHead('Creating plan'),el('p','note blink','Running terraform init and plan, then the deploy guard. Nothing is created.'),run,details());return;}
  if(v==='planned'){
    box.append(el('h2',null,'Review the plan'),run);
    const t=el('div','tiles');
    t.append(tile('Resources',r.resources),tile('Cost / month',costText(r)),tile('Guard','PASS','ok'),tile('Project',r.project));
    box.append(t);
    if(r.by_type){const l=el('div','rl');for(const k of Object.keys(r.by_type)){const row=el('div','row');row.append(el('span','mono',k),el('span','note',String(r.by_type[k])));l.append(row);}box.append(l);}
    box.append(details());
    box.append(waitNote('Waiting for your approval: type the run id and click Approve to continue.'));
    box.append(el('p','note','Approving lets the Deployer create '+r.resources+' resources in '+r.project+'. Only you can do this; the agents cannot.'));
    box.append(confirmRow(r,'Approve','ok',v=>post('/api/actions/'+r.run_id+'/approve',{confirm:v}).then(()=>refreshRun(r.run_id)).catch(e=>{S.err=e.message;render();})));
    box.append(errLine());return;
  }
  if(v==='blocked'){
    box.append(el('h2',null,'Blocked by the deploy guard'),run,el('p','note','This plan cannot be approved. Nothing was created.'));
    const l=el('div','rl');for(const x of (r.violations||[])){l.append(el('div','row',x));}box.append(l);
    if((r.violations||[]).some(x=>/outside the allowed regions/.test(x)))box.append(el('p','note','The design itself is fine. This platform only deploys to its approved regions (see the list above), so the request has to use one of them. Use Fix and redesign and name an allowed region, or leave the region out to get asia-south1.'));
    if((r.violations||[]).some(x=>/exceeds the cap/.test(x)))box.append(el('p','note','The design itself is fine, but its worst-case cost is above this platform\'s monthly cap. Use Fix and redesign with a smaller option.'));
    box.append(details());
    box.append(el('div','bar'));box.lastChild.append(btn('Fix and redesign','primary',newRequest),btn('Create plan again','',()=>startPlan(r.run_id)));box.append(errLine());return;
  }
  if(v==='stale'){
    box.append(el('h2',null,'The plan is out of date'),run,el('p','note','The Terraform files changed after the plan was made, so the approval no longer counts. Create the plan again.'));
    const bar=el('div','bar');bar.append(btn('Create plan','primary flash',()=>startPlan(r.run_id)));box.append(bar,errLine());return;
  }
  if(v==='approved'){
    box.append(el('h2',null,'Approved'),run,el('p','note','The plan is locked. Any change to the files makes it stale. Deploy creates the resources in '+r.project+'.'));
    box.append(waitNote('Waiting for you: click \u201cDeploy to sandbox\u201d to start the deployment.'));
    const bar=el('div','bar');bar.append(btn('Deploy to sandbox','primary flash',()=>startDeploy(r.run_id)));box.append(bar,details(),errLine());return;
  }
  if(v==='deploying'){box.append(busyHead('Deploying'),el('p','note blink','Applying the plan, then the Observer checks health and drift.'),run,details());return;}
  if(v==='applied'){
    box.append(el('h2',null,'Deployed'),run);
    const ob=lastStep('observer');
    const t=el('div','tiles');
    t.append(tile('Status','Deployed','ok'),tile('Resources',r.resources),tile('Health',healthText(r,ob)),tile('Drift',driftText(r,ob)));
    box.append(t,el('p','note','Running in GCP. Delete it when you are done testing.'));
    if(r.request)box.append(el('p','req','Request: '+r.request));
    if(ageEl(r))box.append(ageEl(r));
    if(r.items&&r.items.length)box.append(itemsEl(r));
    box.append(details());
    const bar=el('div','bar');
    if(!S.delAsk)bar.append(btn('Delete resources','danger',()=>{S.delAsk=true;render();}));
    bar.append(btn('New request','',newRequest));
    box.append(bar);
    {const k=keepBtn(r);if(k)bar.append(k);}
    if(S.delAsk){box.append(el('p','note','This permanently deletes the '+((r.items||[]).length||r.resources)+' resources listed above in '+r.project+'.'));box.append(confirmRow(r,'Confirm delete','danger',v=>startDelete(r.run_id,v)));}
    box.append(errLine());return;
  }
  if(v==='partial'){
    box.append(el('h2','run','Deploy failed part-way'),run,el('p','note','Some resources may have been created before the error. Delete them, then design again. Nothing else is needed.'),details());
    const bar=el('div','bar');
    if(!S.delAsk)bar.append(btn('Delete resources','danger',()=>{S.delAsk=true;render();}));
    bar.append(btn('New request','',newRequest));
    box.append(bar);
    if(S.delAsk){box.append(el('p','note','This deletes whatever this run created in '+r.project+'.'));box.append(confirmRow(r,'Confirm delete','danger',v=>startDelete(r.run_id,v)));}
    box.append(errLine());return;
  }
  if(v==='deleting'){box.append(busyHead('Deleting resources','blink run'),el('p','note run blink','Delete is running: terraform destroy. This can take a few minutes.'),run,details());return;}
  if(v==='destroyed'){
    box.append(el('h2',null,'Resources deleted'),run,el('p','note','Everything this run created has been removed.'));
    const bar=el('div','bar');bar.append(btn('New request','primary',newRequest));box.append(bar);return;
  }
}
function bridge(box,v,r,toDeploy){
  if(toDeploy){
    box.append(el('h2',null,v==='destroyed'?'Resources deleted':'Continue in the Deploy tab'));
    if(r){const p=el('p','note');p.append(ridLine(r.run_id));box.append(p);
      const tl=el('div','tiles');tl.append(tile('Status',LABEL[r.status]||r.status),tile('Resources',r.resources),tile('Cost / month',costText(r)));box.append(tl);}
    const bar=el('div','bar');
    if(v!=='destroyed')bar.append(btn('Continue to Deploy','primary',()=>showTab('deploy')));
    bar.append(btn('New request',v==='destroyed'?'primary':'',newRequest));box.append(bar);return;
  }
  box.append(el('h2',null,'Nothing to deploy yet'));
  box.append(el('p','note',r?'This run is not ready to deploy ('+(LABEL[r.status]||r.status)+'). Finish the Design steps first.':'Design and plan something first, then come back here to approve and deploy.'));
  const bar=el('div','bar');bar.append(btn('Back to Design','primary',()=>showTab('design')));box.append(bar);
}
function runButtons(run){
  const d=el('div','bar');
  if(run.status!=='destroyed')d.append(btn('Open','',()=>selectRun(run.run_id)));
  if(run.request)d.append(btn('Use again','',()=>{newRequest();S.text=run.request;render();window.scrollTo({top:0,behavior:'smooth'});}));
  if(['destroyed','designed','blocked','stale','planned','approved'].indexOf(run.status)>=0){
    let ask=false;const b=btn('Remove','',async()=>{
      if(!ask){ask=true;b.textContent='Click again to remove';return;}
      try{await post('/api/actions/'+run.run_id+'/remove');if(S.run&&S.run.run_id===run.run_id)S.run=null;await loadRuns();render();}
      catch(e){S.err=String(e.message||e);render();}
    });d.append(b);
  }
  return d;
}
async function removeFinished(){
  try{await post('/api/actions/remove-finished');await loadRuns();render();}catch(e){S.err=String(e.message||e);render();}
}
function renderRuns(){
  const tb=$('runs'),tdb=$('tdruns');tb.textContent='';tdb.textContent='';
  let deployed=0;
  for(const run of S.runs){
    const b=el('span','badge '+(run.status==='applied'?'deployed':(run.status==='partial'?'blocked':run.status)),LABEL[run.status]||run.status);
    const tr=document.createElement('tr');
    tr.append(cell(runCell(run,run.status==='applied'||run.status==='partial')),cell(b),cell(run.resources),cell(costText(run)),cell(runButtons(run)));
    tb.append(tr);
    if(run.status==='applied'||run.status==='partial'){
      deployed++;
      const tr2=document.createElement('tr'),acts=el('div');
      confirmBox2(acts,run);
      {const k=keepBtn(run);if(k){acts.append(document.createTextNode(' '));acts.append(k);}}
      tr2.append(cell(runCell(run,true)),cell(run.resources),cell(costText(run)),cell(acts));tdb.append(tr2);
    }
  }
  if(!deployed){const tr=document.createElement('tr');tr.append(cell('Nothing is deployed right now, so there is nothing to delete.'),cell(''),cell(''),cell(''));tdb.append(tr);}
  $('tdcount').textContent=deployed?'('+deployed+')':'';
}
function render(){renderChips();panel();renderRuns();renderBanner();
  if(S.job&&S.job.state==='running'&&S.job.kind==='teardown'&&$('status2')&&!$('status2').querySelector('.sp'))setBusy($('status2'),'Deleting resources ... running (can take several minutes)');
  else if(!window.delBusy&&$('status2')&&$('status2').querySelector('.sp')){$('status2').textContent='';$('status2').className='note';}}

async function post(path,body){
  const r=await fetch(path,{method:'POST',headers:H,body:JSON.stringify(body||{})});
  let d={};try{d=await r.json();}catch(e){}
  if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:JSON.stringify(d.detail||'Request failed'));
  return d;
}
async function loadLast(run){
  // After a reload the agent output and any error are gone from the page, so read them back from the run's saved last job.
  if(!run||jobRunning())return;
  try{
    const r=await fetch('/api/runs/'+run.run_id+'/last_job',{headers:H});if(!r.ok)return;
    const lj=(await r.json()).job;if(!lj)return;
    if(!S.steps.length){S.steps=lj.steps||[];S.base=S.steps;}
    if(lj.state==='failed'&&lj.error&&!S.err)S.err=lj.error;
  }catch(e){}
}
async function resumeActive(){
  // A job that was still running when the page was reloaded: pick it up and keep following it.
  try{
    const r=await fetch('/api/jobs/active',{headers:H});if(!r.ok)return false;
    const j=(await r.json()).job;if(!j)return false;
    S.job={kind:j.kind,state:'running',steps:j.steps||[],run_id:j.run_id,waiting:j.waiting};S.steps=S.base.concat(j.steps||[]);
    if(j.run_id){const f=S.runs.find(x=>x.run_id===j.run_id);if(f){S.run=f;location.hash='run='+f.run_id;}}
    if(j.kind==='teardown')showTab('delete',true);else autoTab();render();pollJob(j.id,j.kind);return true;
  }catch(e){return false;}
}
async function quietRefresh(){
  if(!actions||jobRunning())return;
  const before=S.run?S.run.status:null,n=S.runs.length;
  await loadRuns();
  if((S.run?S.run.status:null)!==before||S.runs.length!==n){if(S.run)await loadLast(S.run);autoTab();render();}
}
async function loadRuns(){
  const r=await fetch('/api/runs',{headers:H});if(!r.ok)return;
  S.runs=(await r.json()).runs;
  try{const t=await fetch('/api/tested',{headers:H});if(t.ok)S.tested=(await t.json()).requests||[];}catch(e){}
  if(S.run){const f=S.runs.find(x=>x.run_id===S.run.run_id);if(f)S.run=f;}
}
async function refreshRun(id){await loadRuns();S.run=S.runs.find(x=>x.run_id===id)||S.run;S.err='';S.delAsk=false;autoTab();render();}
async function selectRun(id){S.run=S.runs.find(x=>x.run_id===id)||null;S.job=null;S.steps=[];S.base=[];S.err='';S.delAsk=false;location.hash='run='+id;autoTab();render();window.scrollTo({top:0,behavior:'smooth'});await loadLast(S.run);render();}
function newRequest(){S.run=null;S.job=null;S.steps=[];S.base=[];S.err='';S.delAsk=false;history.replaceState(null,'',location.pathname);showTab('design');}

async function pollJob(id,kind){
  while(true){
    await new Promise(r=>setTimeout(r,3000));
    let j;
    try{
      const r=await fetch('/api/jobs/'+id,{headers:H});j=await r.json();
      if(!r.ok){S.err=j.detail||'Lost track of the job. The server may have restarted.';S.job={kind,state:'failed',steps:S.job?S.job.steps:[]};break;}
    }catch(e){S.err='Network error while waiting for the job.';S.job={kind,state:'failed',steps:S.job?S.job.steps:[]};break;}
    S.job={kind,state:j.state,steps:j.steps,run_id:j.run_id,waiting:j.waiting};
    S.steps=S.base.concat(j.steps);
    if(j.state==='running'){render();continue;}
    if(j.state==='failed')S.err=j.error||'The job failed.';
    break;
  }
  await loadRuns();
  const rid=S.job&&S.job.run_id;
  if(rid){S.run=S.runs.find(x=>x.run_id===rid)||S.run;if(S.run)location.hash='run='+S.run.run_id;}
  if(kind==='design'&&S.job&&S.job.state==='done'&&!S.run)S.err='The design finished but no run was found.';
  if(S.job&&S.job.state==='done'&&(kind==='plan'||kind==='teardown'))autoTab();
  render();
}
async function startJob(path,body,kind){
  S.err='';
  try{
    const d=await post(path,body);
    S.job={kind,state:'running',steps:[]};
    render();pollJob(d.job_id,kind);
  }catch(e){
    S.err=e.message;
    if(/not approved|already|Run is|stale|Another job/i.test(e.message)){S.err=e.message+' This page was out of date and has been refreshed.';await loadRuns();if(S.run)await loadLast(S.run);autoTab();}
    render();
  }
}
function startDesign(){
  const text=(S.text||'').trim();
  if(text.length<10){S.err='Describe the request in a sentence or more.';render();return;}
  if(!actions){designOnly(text);return;}
  const norm=x=>String(x||'').toLowerCase().replace(/\s+/g,' ').trim();
  const dup=S.runs.find(x=>(x.status==='applied'||x.status==='partial')&&norm(x.request)===norm(text));
  S.dupNote=dup?'The same request is already live as '+dup.run_id+'. This creates a separate copy with its own names. Delete one of them when you are done.':'';
  S.run=null;S.steps=[];S.base=[];S.delAsk=false;history.replaceState(null,'',location.pathname);showTab('design',true);
  startJob('/api/actions/design',{request:text},'design');
}
function startPlan(id){showTab('design',true);S.base=S.steps.slice();startJob('/api/actions/'+id+'/plan',{},'plan');}
function startDeploy(id){showTab('deploy',true);S.base=S.steps.slice();startJob('/api/actions/'+id+'/deploy',{},'deploy');}
function startDelete(id,confirm){S.base=S.steps.slice();S.delAsk=false;startJob('/api/actions/'+id+'/teardown',{confirm},'teardown');}
async function designOnly(text){
  const out=$('out');out.textContent='';S.err='Running (this takes up to a minute)...';render();
  try{
    const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request:text})});
    const d=await r.json();
    if(!r.ok){S.err=d.detail||'Request failed';render();return;}
    S.err='Done.';render();
    for(const s of d.steps){const b=el('div','step');b.append(el('h3',null,s.agent),el('pre',null,s.text));out.append(b);}
  }catch(e){S.err='Network error';render();}
}

function confirmBox2(acts,run){
  acts.append(btn('Delete resources','danger',()=>{
    acts.textContent='';
    acts.append(el('div','note','This permanently DELETES the '+((run.items||[]).length||run.resources)+' resources listed here in '+run.project+'.'));
    const inp=el('input');inp.placeholder='type: '+run.run_id;inp.style.width='15rem';
    const go=btn('Confirm delete','danger',()=>{
      if(inp.value.trim()!==run.run_id){$('status2').className='note run';$('status2').textContent='The text does not match the run id ('+run.run_id+').';return;}
      del2(run.run_id,inp.value.trim());});
    acts.append(inp,go,btn('Cancel','',()=>renderRuns()));inp.focus();}));
}
async function del2(id,confirm){
  const out=$('out2'),st=$('status2');out.textContent='';window.delBusy=true;
  try{
    const d=await post('/api/actions/'+id+'/teardown',{confirm});
    setBusy(st,'Deleting resources ... running (can take several minutes)');
    while(true){
      await new Promise(r=>setTimeout(r,3000));
      const r=await fetch('/api/jobs/'+d.job_id,{headers:H});const j=await r.json();
      if(!r.ok){st.textContent=j.detail||'Job lookup failed';return;}
      out.textContent='';
      for(const s of j.steps){const b=el('div','step');b.append(el('h3',null,s.agent),el('pre',null,s.text));out.append(b);}
      if(j.state==='done'){st.className='note okc';st.textContent='Delete resources: done.';break;}
      if(j.state==='failed'){st.className='note run';st.textContent='Delete resources failed: '+j.error;break;}
    }
  }catch(e){st.className='note run';st.textContent='Error: '+e.message;}
  window.delBusy=false;await loadRuns();render();
}
(async()=>{
  const m=await (await fetch('/api/mode')).json();actions=m.actions;loadFx();setInterval(loadFx,3600000);LIMITS={max_live:m.max_live||3,warn_hours:m.warn_hours||1,auto_delete_hours:m.auto_delete_hours||0,max_extensions:m.max_extensions||2,extend_hours:m.extend_hours||1};
  if(actions){$('runsbox').style.display='block';await loadRuns();
    const h=(location.hash.match(/run=([\w-]+)/)||[])[1];
    const hr=h&&S.runs.find(x=>x.run_id===h);
    // Reopen the run in the address only if it is the newest or still deployed; an older run would be a dead end.
    if(hr&&(hr.status==='applied'||hr.status==='partial'||S.runs[0].run_id===h)){S.run=hr;autoTab();await loadLast(hr);}
    else if(h)history.replaceState(null,'',location.pathname);
    await resumeActive();}
  else{$('phasebar').style.display='none';$('tabY').style.display='none';$('tabX').style.display='none';$('tabA').style.display='none';
    const b=$('modebanner');b.className='banner';b.textContent='Design-only mode: designs, reviews and costs. To deploy, run this UI on your machine with AGENTOPS_UI_ACTIONS=true.';}
  render();
  try{const q=await (await fetch('/api/quality')).json();
    if(q&&q.total){const t=$('qualitytile'),ok=q.passed===q.total,d=new Date(q.at);
      t.style.display='flex';t.className='banner qb'+(ok?'':' warn');
      $('qmsg').textContent='';const blk=t=>{const x=el('span',null,t);x.style.color='#000';return x;};
      $('qmsg').append(el('b',null,'Agent Quality:'),' ',blk('['+q.passed+'/'+q.total+']'),' Evaluation cases passed on '+d.toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric'})+' ',blk('(Model Cost USD '+Number(q.usd||0).toFixed(2)+')'),'.');
      const cs=q.cases||[],has=k=>cs.some(c=>c[k]!==undefined&&c[k]!==null);
      const cols=[['id','Case'],['passed','Result'],['cost','Cost / month'],['tokens','Tokens'],['seconds','Seconds'],['problems','Problems']].filter(k=>k[0]==='id'||k[0]==='passed'||has(k[0]));
      const tb=el('table'),hr=el('tr');cols.forEach(k=>hr.append(el('th',null,k[1])));const th=el('thead');th.append(hr);tb.append(th);
      const body=el('tbody');
      cs.forEach(c=>{const tr=el('tr');cols.forEach(k=>{const v=c[k[0]];
        if(k[0]==='passed'){const td=el('td',c.passed?'ok':'no',c.passed?'PASS':'FAIL');tr.append(td);}
        else tr.append(cell(v==null?'':((k[0]==='cost'||k[0]==='seconds')&&typeof v==='number'?v.toFixed(1):v)));});body.append(tr);});
      tb.append(body);const qd=$('qdetail');qd.textContent='';
      qd.append(el('div','qhead','Agent evaluation: '+q.passed+'/'+q.total+' passed'));
      qd.append(el('div','qsub','Model calls cost about USD '+Number(q.usd||0).toFixed(2)+(q.tokens?' ('+Number(q.tokens).toLocaleString('en-US')+' tokens).':'.')));
      qd.append(tb);
      $('qtoggle').onclick=()=>{const x=$('qdetail'),open=x.style.display==='none';x.style.display=open?'block':'none';$('qtoggle').textContent=open?'Hide results':'View results';};}}catch(e){}
  setInterval(()=>{if(actions)renderBanner();},60000);
  setInterval(quietRefresh,15000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)quietRefresh();});
})();
</script></div></body></html>"""


_ICON = Path(__file__).parent / "assets" / "gcp-cloud.png"
_ICONS = Path(__file__).parent / "assets" / "icons"


@app.get("/assets/icons/{name}.svg")
def service_icon(name: str) -> Response:
    """Google Cloud service icons used by the architecture diagram. Only plain file names from the icons folder."""
    f = _ICONS / f"{name}.svg"
    if not re.fullmatch(r"[A-Za-z0-9-]+", name) or not f.is_file():
        return Response(status_code=404)
    return Response(content=f.read_bytes(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/assets/gcp-cloud.png")
def icon() -> Response:
    data = _ICON.read_bytes() if _ICON.exists() else b""
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store"})
