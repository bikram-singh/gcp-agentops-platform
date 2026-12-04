from agents.deployer.exists import existing_name_violations, taken
from agents.security_reviewer.rules import review_directory

PLAN = {"resource_changes": [
    {"address": "google_compute_instance.jump", "type": "google_compute_instance", "mode": "managed",
     "change": {"actions": ["create"], "after": {"name": "jump-vm", "zone": "us-central1-a"}}},
    {"address": "google_compute_network.vpc", "type": "google_compute_network", "mode": "managed",
     "change": {"actions": ["create"], "after": {"name": None}}},  # suffixed: unknown until apply
    {"address": "google_pubsub_topic.t", "type": "google_pubsub_topic", "mode": "managed",
     "change": {"actions": ["create"], "after": {"name": "free-topic"}}},
]}


def test_existing_exact_name_is_blocked_and_free_one_is_not():
    seen = []

    def check(url, rtype):
        seen.append(url)
        return "instances/jump-vm" in url

    out = existing_name_violations(PLAN, "sbx", check)
    assert len(out) == 1 and "jump-vm" in out[0] and "already taken" in out[0] and "us-central1-a" in out[0]
    assert len(seen) == 2  # the suffixed network is never looked up


def test_unanswerable_lookup_does_not_block():
    assert existing_name_violations(PLAN, "sbx", lambda u, t: None) == []


def test_taken_status_codes():
    class S:
        def __init__(self, c): self.c = c
        def get(self, url, timeout=0): return type("R", (), {"status_code": self.c})()
    assert taken("u", "google_compute_instance", S(200)) is True
    assert taken("u", "google_compute_instance", S(404)) is False
    assert taken("u", "google_compute_instance", S(403)) is None
    assert taken("u", "google_storage_bucket", S(403)) is True


def test_reviewer_accepts_a_name_the_request_asked_for(tmp_path):
    tf = 'resource "google_compute_instance" "j" {\n  name = "jump-vm"\n  machine_type = "e2-micro"\n}\n'
    (tmp_path / "main.tf").write_text(tf)
    assert any(f["rule"] == "UNIQUE-NAME" for f in review_directory(tmp_path)["findings"])
    (tmp_path / "REQUEST.txt").write_text("A private VM named jump-vm")
    assert not any(f["rule"] == "UNIQUE-NAME" for f in review_directory(tmp_path)["findings"])


def test_diagram_graph(tmp_path):
    from agents.common.diagram import build_graph

    (tmp_path / "main.tf").write_text(
        'resource "random_id" "suffix" {\n byte_length = 2\n}\n'
        'resource "google_compute_network" "vpc" {\n name = "v"\n}\n'
        'resource "google_compute_subnetwork" "sn" {\n name = "s"\n network = google_compute_network.vpc.id\n}\n'
        'resource "google_project_iam_member" "m" {\n member = "x"\n}\n')
    g = build_graph(tmp_path)
    assert {n["name"] for n in g["nodes"]} == {"vpc", "sn"}
    assert g["edges"] == [{"from": "google_compute_subnetwork.sn", "to": "google_compute_network.vpc"}]
    assert g["hidden"] == {"apis_and_helpers": 1, "iam_bindings": 1}
    assert g["nodes"][0]["kind"] in ("VPC network", "Subnet")


def test_every_diagram_icon_exists_and_route_is_safe():
    from pathlib import Path
    from fastapi.testclient import TestClient
    from agents.common.diagram import ICONS
    from ui.app import app

    folder = Path("ui/assets/icons")
    missing = sorted({n for n in ICONS.values() if not (folder / f"{n}.svg").is_file()})
    assert not missing, missing
    c = TestClient(app)
    ok = c.get("/assets/icons/Compute-Engine.svg")
    assert ok.status_code == 200 and ok.headers["content-type"].startswith("image/svg+xml")
    assert c.get("/assets/icons/nope.svg").status_code == 404
    assert c.get("/assets/icons/..%2Fapp.svg").status_code in (404, 422)
