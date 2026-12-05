import pytest
from fastapi.testclient import TestClient

from agents.deployer import tools as dep
from ui.app import app

client = TestClient(app)


def test_index_and_health():
    assert client.get("/healthz").json() == {"status": "ok"}
    assert "GCP AgentOps Platform" in client.get("/").text


def test_run_validates_input():
    assert client.post("/api/run", json={"request": "hi"}).status_code == 422
    assert client.post("/api/run", json={"request": "x" * 5000}).status_code == 422


def test_deploy_disabled_flag_blocks_plan_and_apply(monkeypatch):
    monkeypatch.setenv("AGENTOPS_DEPLOY_ENABLED", "false")
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    assert dep.plan_terraform("x")["status"] == "refused"
    assert dep.apply_plan("x")["status"] == "refused"
    assert "disabled" in dep.plan_terraform("x")["reason"]


def test_logo_asset_served():
    r = client.get("/assets/gcp-cloud.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert "/assets/gcp-cloud.png" in client.get("/").text


def test_phone_layout_is_scoped_to_small_screens():
    html = client.get("/").text
    assert 'name="viewport"' in html
    assert "@media(max-width:640px)" in html
    # Every phone rule lives inside the media block, so the desktop layout cannot change.
    block = html.split("@media(max-width:640px){", 1)[1].split("</style>", 1)[0]
    assert ".tabs{display:flex" in block and "table{display:block" in block
    before = html.split("/* Phone layout.", 1)[0]
    assert "overflow-x:auto" not in before.split(".tabs{display:inline-flex", 1)[1].split("}", 1)[0]
