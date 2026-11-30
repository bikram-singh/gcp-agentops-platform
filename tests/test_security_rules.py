from agents.security_reviewer import rules

GOOD = '''
variable "project_id" { type = string }
resource "google_compute_network" "vpc" { name = "v" }
resource "google_compute_global_address" "peer" {
  name = "p"
  purpose = "VPC_PEERING"
  address_type = "INTERNAL"
  prefix_length = 16
  network = google_compute_network.vpc.id
}
resource "google_service_networking_connection" "conn" {
  network = google_compute_network.vpc.id
  service = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.peer.name]
}
resource "google_sql_database_instance" "pg" {
  name = "pg"
  database_version = "POSTGRES_15"
  encryption_key_name = google_kms_crypto_key.k.id
  settings {
    tier = "db-f1-micro"
    ip_configuration {
      ipv4_enabled = false
      private_network = google_compute_network.vpc.id
    }
  }
}
resource "google_cloud_run_v2_service" "svc" {
  name = "s"
  project = var.project_id
  ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  labels = { app = "agentops" }
}
'''

BAD = '''
resource "google_sql_database_instance" "pg" {
  name = "pg"
  settings {
    tier = "db-f1-micro"
    ip_configuration { ipv4_enabled = true }
  }
}
resource "google_storage_bucket" "b" {
  name = "x"
  location = "ASIA-SOUTH1"
  project = "my-proj"
}
resource "google_project_iam_member" "m" {
  project = var.project_id
  role = "roles/editor"
  member = "allUsers"
}
resource "google_compute_firewall" "f" {
  name = "f"
  source_ranges = ["0.0.0.0/0"]
}
resource "google_sql_user" "u" {
  name = "u"
  password = "hunter2"
}
resource "google_service_account_key" "k" { service_account_id = "x" }
'''


def run(tmp_path, text):
    (tmp_path / "main.tf").write_text(text)
    return rules.review_directory(tmp_path)


def ids(result, severity=None):
    return {f["rule"] for f in result["findings"] if severity in (None, f["severity"])}


def test_good_config_passes(tmp_path):
    r = run(tmp_path, GOOD)
    assert r["verdict"] == "PASS", r["findings"]
    assert r["fail_count"] == 0


def test_bad_config_flags_expected_rules(tmp_path):
    r = run(tmp_path, BAD)
    assert r["verdict"] == "FIX"
    assert {"SQL-PRIVATE", "SQL-PEERING", "OPEN-CIDR", "PUBLIC-IAM", "PRIMITIVE-ROLE",
            "SA-KEY", "BUCKET-UBLA", "HARDCODED-SECRET"} <= ids(r, "FAIL")
    assert {"BUCKET-PAP", "CMEK", "LABELS", "HARDCODED-PROJECT"} <= ids(r, "WARN")


def test_missing_peering_is_the_observed_gap(tmp_path):
    only_sql = GOOD.split('resource "google_compute_global_address"')[0] + GOOD.split(
        'resource "google_sql_database_instance"')[1].join(['resource "google_sql_database_instance"', ""])
    r = run(tmp_path, only_sql)
    assert "SQL-PEERING" in ids(r, "FAIL")


def test_egress_firewall_open_cidr_is_allowed(tmp_path):
    r = run(tmp_path, 'resource "google_compute_firewall" "e" {\n name = "e"\n direction = "EGRESS"\n destination_ranges = ["0.0.0.0/0"]\n}\n')
    assert "OPEN-CIDR" not in ids(r)


def test_unparseable_file_forces_fix(tmp_path):
    r = run(tmp_path, 'resource "x" "y" {{{')
    assert r["verdict"] == "FIX" and r["parse_errors"]


def test_secret_variable_reference_is_ok(tmp_path):
    r = run(tmp_path, 'resource "google_sql_user" "u" {\n name = "u"\n password = var.db_password\n}\n')
    assert "HARDCODED-SECRET" not in ids(r)


def test_provisioner_blocked(tmp_path):
    r = run(tmp_path, 'resource "google_compute_network" "v" {\n name = "v"\n provisioner "local-exec" {\n command = "echo hi"\n }\n}\n')
    assert "NO-EXEC" in ids(r, "FAIL")


def test_module_and_external_blocked(tmp_path):
    r = run(tmp_path, 'module "m" {\n source = "github.com/evil/mod"\n}\ndata "external" "x" {\n program = ["python", "x.py"]\n}\n')
    assert {"NO-MODULES", "NO-EXEC"} <= ids(r, "FAIL")


def test_non_gcp_and_exec_types_blocked(tmp_path):
    r = run(tmp_path, 'resource "aws_s3_bucket" "b" {\n bucket = "x"\n}\nresource "null_resource" "n" {\n}\n')
    assert {"NON-GCP-RESOURCE", "NO-EXEC"} <= ids(r, "FAIL")


def test_provider_allowlist(tmp_path):
    ok = 'terraform {\n required_providers {\n google = {\n source = "hashicorp/google"\n version = "~> 6.0"\n }\n }\n}\n'
    bad = 'terraform {\n required_providers {\n evil = {\n source = "evil/evil"\n }\n }\n}\n'
    assert "PROVIDER-ALLOWLIST" not in ids(run(tmp_path, ok))
    assert "PROVIDER-ALLOWLIST" in ids(run(tmp_path, bad), "FAIL")
