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
