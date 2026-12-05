from agents.security_reviewer import rules

GOOD = '''
variable "project_id" { type = string }
resource "random_id" "suffix" { byte_length = 2 }
resource "google_compute_network" "vpc" { name = "v-${random_id.suffix.hex}" }
resource "google_compute_global_address" "peer" {
  name = "p-${random_id.suffix.hex}"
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
  name = "pg-${random_id.suffix.hex}"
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
  name = "s-${random_id.suffix.hex}"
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
            "SA-KEY", "BUCKET-UBLA", "HARDCODED-SECRET", "HARDCODED-PROJECT"} <= ids(r, "FAIL")
    assert {"BUCKET-PAP", "CMEK", "LABELS"} <= ids(r, "WARN")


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


TYPED_NAME = '''
resource "google_pubsub_topic" "t" { name = "uploads-topic" }
resource "google_pubsub_subscription" "s" {
  name  = "uploads-sub"
  topic = google_pubsub_topic.t.name
}
resource "google_pubsub_subscription_iam_member" "m" {
  subscription = "uploads-sub"
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:x@y.iam.gserviceaccount.com"
}
'''


def test_typed_name_iam_target_is_flagged_and_reference_is_not(tmp_path):
    r = run(tmp_path, TYPED_NAME)
    assert "IAM-LITERAL-TARGET" in {f["rule"] for f in r["findings"]} and r["verdict"] == "FIX"
    (tmp_path / "main.tf").write_text(TYPED_NAME.replace('subscription = "uploads-sub"', "subscription = google_pubsub_subscription.s.name"))
    r2 = rules.review_directory(tmp_path)
    assert "IAM-LITERAL-TARGET" not in {f["rule"] for f in r2["findings"]}


def test_fixed_names_are_flagged_and_suffixed_names_are_not(tmp_path):
    fixed = 'resource "google_pubsub_topic" "t" {\n name = "events"\n}\n'
    (tmp_path / "main.tf").write_text(fixed)
    res = rules.review_directory(tmp_path)
    assert any(f["rule"] == "UNIQUE-NAME" and f["severity"] == "FAIL" for f in res["findings"])
    (tmp_path / "main.tf").write_text('resource "random_id" "suffix" {\n byte_length = 2\n}\n'
                                      'resource "google_pubsub_topic" "t" {\n name = "events-${random_id.suffix.hex}"\n}\n')
    res = rules.review_directory(tmp_path)
    assert not any(f["rule"] == "UNIQUE-NAME" for f in res["findings"])


def test_redis_rules(tmp_path):
    bad = 'resource "google_redis_instance" "r" {\n  name = "r-${random_id.suffix.hex}"\n  memory_size_gb = 1\n}\n'
    res = run(tmp_path, bad)
    found = {(f["rule"], f["severity"]) for f in res["findings"]}
    assert ("REDIS-NETWORK", "FAIL") in found and ("REDIS-AUTH", "WARN") in found and ("REDIS-TLS", "WARN") in found
    good = ('resource "google_redis_instance" "r" {\n  name = "r-${random_id.suffix.hex}"\n  memory_size_gb = 1\n'
            '  authorized_network = google_compute_network.v.id\n  auth_enabled = true\n  transit_encryption_mode = "SERVER_AUTHENTICATION"\n}\n')
    assert not any(f["rule"].startswith("REDIS") for f in run(tmp_path, good)["findings"])
