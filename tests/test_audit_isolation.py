import os
import sys
import types


def test_tests_never_reach_the_real_audit_table(monkeypatch, tmp_path):
    from agents.common import audit, config

    calls = []

    class FakeClient:
        def insert_rows_json(self, table, rows):
            calls.append(table)
            return []

    fake = types.ModuleType("google.cloud.bigquery")
    fake.Client = FakeClient
    monkeypatch.setitem(sys.modules, "google.cloud.bigquery", fake)
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    assert os.getenv("AGENTOPS_AUDIT_TABLE") is None
    audit.record("unit_test", "run-x")
    assert calls == []
