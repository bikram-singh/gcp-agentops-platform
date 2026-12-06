"""The 8 data engineering chips added in stage96, plus the higher caps and longer timeouts."""
import re
from pathlib import Path

import pytest
import yaml

from agents.common import config
from agents.deployer import guard, teardown, tools
from agents.security_reviewer.rules import load_resources, quick_findings, review_directory
from evals import checks, runner

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "stage96"
NEW_TYPES = {
    "google_dataproc_cluster", "google_dataflow_job", "google_dataplex_lake", "google_dataplex_zone", "google_dataplex_asset",
    "google_bigquery_analytics_hub_data_exchange", "google_bigquery_analytics_hub_listing", "google_bigtable_instance",
    "google_bigtable_table", "google_data_fusion_instance", "google_composer_environment",
}
CHIP_CASE = {
    "Pub/Sub to Storage": ("pubsub-to-storage", "gcs"), "Dataproc": ("dataproc-single-node", "dataproc"),
    "Dataflow": ("dataflow-wordcount", "dataflow"), "Dataplex": ("dataplex-lake", "dataplex"),
    "Analytics Hub": ("analytics-hub", "ahub"), "Bigtable": ("bigtable-instance", "bigtable"),
    "Data Fusion": ("data-fusion", "fusion"), "Composer (Airflow)": ("composer-environment", "composer"),
}


def _fails(tmp_path, hcl):
    (tmp_path / "main.tf").write_text(hcl)
    return {f["rule"] for f in review_directory(tmp_path)["findings"] if f["severity"] == "FAIL"}


def _cases():
    return {c["id"]: c for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}


def test_types_apis_and_prices():
    assert NEW_TYPES <= guard.ALLOWED_TYPES
    assert {"dataproc.googleapis.com", "dataflow.googleapis.com", "dataplex.googleapis.com", "analyticshub.googleapis.com",
            "bigtableadmin.googleapis.com", "bigtable.googleapis.com", "datafusion.googleapis.com", "composer.googleapis.com"} <= guard.ALLOWED_APIS
    data = yaml.safe_load(open(ROOT / "policies" / "cost_assumptions.yaml", encoding="utf-8"))
    assert NEW_TYPES <= set(data["resources"]) | set(data["free_types"])
    assert "google_bigtable_instance" in guard.DELETION_PROTECTED_TYPES


def test_chips_are_listed_once_slow_ones_last():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    cases = _cases()
    for chip, (case, _) in CHIP_CASE.items():
        assert src.count(f"['{chip}',") == 1, chip
        assert case in cases
    assert src.index("['Central audit log',") < src.index("['Pub/Sub to Storage',")
    assert src.index("['Bigtable',") < src.index("['Data Fusion',") < src.index("['Composer (Airflow)',") < src.index("['Insecure: public bucket',")
    chips = dict(re.findall(r"\['([^']+)','([^']+)'\]", src))
    for chip, (case, _) in CHIP_CASE.items():
        assert chips[chip] == cases[case]["request"]
    assert len(cases) >= 57


@pytest.mark.parametrize("chip", sorted(CHIP_CASE))
def test_fixture_satisfies_its_eval_case_reviewer_and_guard(chip, monkeypatch):
    case_id, folder = CHIP_CASE[chip]
    monkeypatch.setattr(config, "OUTPUT_DIR", str(FIX))
    directory = FIX / folder
    result = checks.check_design(_cases()[case_id], directory)
    assert result["failures"] == [], result["failures"]
    resources, errors = load_resources(directory)
    assert not errors and resources
    assert [f for f in quick_findings(directory) if f["severity"] == "FAIL"] == []
    from tests.test_stage95_chips import _plan_from
    assert guard.evaluate_plan(_plan_from(directory), 50, 5000, project="sandbox-x") == []


# ---- reviewer rules -------------------------------------------------------------------------------------------------

def test_dataproc_must_be_private_single_node_with_own_buckets_and_firewall(tmp_path):
    bad = ('resource "google_dataproc_cluster" "c" {\n name = "c"\n cluster_config {\n  worker_config {\n   num_instances = 2\n  }\n }\n}\n')
    assert {"DATAPROC-NETWORK", "DATAPROC-SA", "DATAPROC-BUCKET", "DATAPROC-SINGLE", "DATAPROC-FIREWALL"} <= _fails(tmp_path, bad)


def test_dataflow_needs_bounded_private_workers_and_cancel_on_delete(tmp_path):
    bad = 'resource "google_dataflow_job" "j" {\n name = "j"\n temp_gcs_location = "gs://x/tmp"\n}\n'
    assert {"DATAFLOW-TEMP", "DATAFLOW-SA", "DATAFLOW-NETWORK", "DATAFLOW-DELETE", "DATAFLOW-WORKERS"} <= _fails(tmp_path, bad)


def test_dataplex_asset_must_reference_its_bucket_and_zone_its_lake(tmp_path):
    bad = ('resource "google_dataplex_asset" "a" {\n resource_spec {\n  name = "projects/_/buckets/b"\n  type = "STORAGE_BUCKET"\n }\n}\n'
           'resource "google_dataplex_zone" "z" {\n lake = "l"\n}\n')
    assert {"DATAPLEX-ASSET-REF", "DATAPLEX-LAKE-REF"} <= _fails(tmp_path, bad)


def test_analytics_hub_ids_cannot_have_hyphens(tmp_path):
    bad = ('resource "google_bigquery_analytics_hub_data_exchange" "e" {\n data_exchange_id = "my-exchange"\n}\n'
           'resource "google_bigquery_analytics_hub_listing" "l" {\n listing_id = "my-listing"\n data_exchange_id = "x"\n bigquery_dataset {\n  dataset = "p/d"\n }\n}\n')
    assert {"AHUB-ID-CHARS", "AHUB-DATASET-REF", "AHUB-EXCHANGE-REF"} <= _fails(tmp_path, bad)


def test_bigtable_zone_nodes_and_protection(tmp_path):
    bad = ('resource "google_bigtable_instance" "b" {\n name = "bt-x"\n deletion_protection = true\n cluster {\n  cluster_id = "c1-abcdef"\n  zone = "us-central1-b"\n  num_nodes = 3\n }\n}\n')
    assert {"BT-DELETE-PROTECT", "BT-ZONE", "BT-NODES"} <= _fails(tmp_path, bad)


def test_dataflow_needs_service_identity(tmp_path):
    bad = 'resource "google_dataflow_job" "j" {\n name = "j"\n}\n'
    assert "DATAFLOW-AGENT" in _fails(tmp_path, bad)


def test_data_fusion_needs_agent_and_public(tmp_path):
    bad = 'resource "google_data_fusion_instance" "f" {\n name = "f"\n type = "DEVELOPER"\n private_instance = true\n}\n'
    f = _fails(tmp_path, bad)
    assert "FUSION-AGENT" in f and "FUSION-PRIVATE" in f


def test_data_fusion_only_developer_edition(tmp_path):
    assert "FUSION-EDITION" in _fails(tmp_path, 'resource "google_data_fusion_instance" "f" {\n name = "f"\n type = "ENTERPRISE"\n}\n')


def test_composer_needs_composer3_own_bucket_roles_and_small_size(tmp_path):
    bad = ('resource "google_composer_environment" "c" {\n name = "c"\n config {\n  software_config {\n   image_version = "composer-2.9.0-airflow-2.7.3"\n  }\n }\n}\n')
    assert {"COMPOSER-IMAGE", "COMPOSER-BUCKET", "COMPOSER-SA", "COMPOSER-SIZE", "COMPOSER-ROLE", "COMPOSER-AGENT"} <= _fails(tmp_path, bad)


def test_cloud_storage_subscription_waits_for_the_bucket_grant(tmp_path):
    bad = ('resource "google_pubsub_subscription" "s" {\n name = "s"\n topic = "t"\n cloud_storage_config {\n  bucket = "b"\n }\n}\n')
    assert {"GCS-SUB-ORDER", "GCS-SUB-BUCKET"} <= _fails(tmp_path, bad)


@pytest.mark.parametrize("rtype", sorted({"google_dataproc_cluster", "google_dataflow_job", "google_dataplex_lake", "google_bigtable_instance",
                                          "google_data_fusion_instance", "google_composer_environment",
                                          "google_bigquery_analytics_hub_data_exchange"}))
def test_data_resources_must_wait_for_their_api(tmp_path, rtype):
    assert "API-ORDER" in _fails(tmp_path, f'resource "{rtype}" "x" {{\n name = "x"\n}}\n')


def test_unique_names_apply(tmp_path):
    assert "UNIQUE-NAME" in _fails(tmp_path, 'resource "google_bigtable_instance" "b" {\n name = "bigtable1"\n}\n')


# ---- caps and timeouts ------------------------------------------------------------------------------------------------

def test_cap_and_timeouts_were_raised():
    assert "default     = 70000" in (ROOT / "platform" / "ui_hosting.tf").read_text(encoding="utf-8")
    src = (ROOT / "agents" / "deployer" / "tools.py").read_text(encoding="utf-8")
    assert "timeout=1800" not in src and src.count("timeout=3600") == 4
    assert (ROOT / "agents" / "deployer" / "teardown.py").read_text(encoding="utf-8").count("timeout=3600") == 4
    assert tools.STALE_LOCK_MINUTES >= 75
    assert runner.CASE_SECONDS >= 3000


def test_combined_cost_cap_blocks_a_run_that_would_exceed_one_lakh(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_TOTAL_MAX_INR", "100000")
    monkeypatch.setattr("agents.common.fx.usd_inr", lambda: {"rate": 100.0})
    for name, high in (("a", 600), ("b", 500)):
        d = tmp_path / name
        d.mkdir()
        (d / "plan_summary.json").write_text(json.dumps({"cost": {"high": high}}))
    (tmp_path / "a" / "APPLIED.json").write_text("{}")
    assert "combined cap" in tools.live_cap_reason("b")      # 600 + 500 > 1000
    (tmp_path / "b" / "plan_summary.json").write_text(json.dumps({"cost": {"high": 300}}))
    assert tools.live_cap_reason("b") is None                 # 600 + 300 <= 1000


def test_composer_storage_config_is_a_block_of_the_resource_not_of_config(tmp_path):
    base = ('resource "google_storage_bucket" "b" {\n name = "b"\n}\n'
            'resource "google_composer_environment" "c" {\n name = "c"\n region = "asia-south1"\n%s}\n')
    top = base % ' config {\n  environment_size = "ENVIRONMENT_SIZE_SMALL"\n }\n storage_config {\n  bucket = google_storage_bucket.b.name\n }\n'
    nested = base % ' config {\n  environment_size = "ENVIRONMENT_SIZE_SMALL"\n  storage_config {\n   bucket = google_storage_bucket.b.name\n  }\n }\n'
    assert "COMPOSER-BUCKET" not in _fails(tmp_path, top)
    assert "COMPOSER-BUCKET" in _fails(tmp_path, nested)


def test_platform_project_comes_from_the_environment(monkeypatch):
    from agents.deployer import tools
    monkeypatch.delenv("AGENTOPS_PLATFORM_PROJECT", raising=False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-new-platform-1")
    assert tools.platform_project() == "my-new-platform-1"
    monkeypatch.setenv("AGENTOPS_PLATFORM_PROJECT", "other-2")
    assert tools.platform_project() == "other-2"


def test_every_chip_is_in_exactly_one_group():
    import re
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf8") if "ROOT" in globals() else open("ui/app.py", encoding="utf8").read()
    labels = re.findall(r"^ \['([^']+)','", src, re.M)
    block = src[src.index("const GROUPS=["):src.index("let actions=false;")]
    grouped = re.findall(r'"([^"]+)"', block)
    names = [g for g in grouped if g in ("Compute and workloads", "Networking", "Data engineering", "Databases and storage", "Security and operations")]
    members = [g for g in grouped if g not in names]
    assert len(names) == 5
    assert sorted(members) == sorted(labels), set(members) ^ set(labels)


def test_drift_digest_shows_what_forces_a_replacement():
    from agents.observer.tools import drift_digest
    plan = ("Terraform will perform the following actions:\n\n  # google_dataproc_cluster.c must be replaced\n-/+ resource \"google_dataproc_cluster\" \"c\" {\n"
            "      ~ name = \"a\"\n" + "        unchanged = 1\n" * 400 + "      ~ machine_type = \"e2-standard-2\" -> \"x\" # forces replacement\n    }\n\nPlan: 1 to add, 0 to change, 1 to destroy.\n")
    out = drift_digest(plan)
    assert "must be replaced" in out and "forces replacement" in out and "Plan: 1 to add" in out and "unchanged = 1" not in out


def test_dataplex_asset_needs_the_real_project_id(tmp_path):
    from agents.security_reviewer.rules import review_directory
    hcl = ('resource "google_storage_bucket" "b" {\n name = "x"\n}\n'
           'resource "google_dataplex_asset" "a" {\n resource_spec {\n  name = "projects/_/buckets/${google_storage_bucket.b.name}"\n  type = "STORAGE_BUCKET"\n }\n}\n')
    (tmp_path / "main.tf").write_text(hcl)
    assert "DATAPLEX-ASSET-NAME" in {f["rule"] for f in review_directory(tmp_path)["findings"] if f["severity"] == "FAIL"}
