import time
from pathlib import Path

from agents.common import fx
from agents.common.diagram import build_graph


def test_fx_fetch_cache_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(fx.config, "OUTPUT_DIR", str(tmp_path))
    fx._CACHE.clear()
    calls = []

    def ok():
        calls.append(1)
        return {"rate": 92.5, "date": "2026-12-04", "fetched": time.time()}

    a = fx.usd_inr(fetch=ok)
    assert a == {"rate": 92.5, "date": "2026-12-04", "stale": False}
    fx.usd_inr(fetch=ok)
    assert len(calls) == 1  # cached
    # expired and the service is down: last good rate, marked stale
    later = lambda: time.time() + 13 * 3600
    b = fx.usd_inr(fetch=lambda: None, now=later)
    assert b["rate"] == 92.5 and b["stale"] is True


def test_fx_never_invents_a_rate(tmp_path, monkeypatch):
    monkeypatch.setattr(fx.config, "OUTPUT_DIR", str(tmp_path))
    fx._CACHE.clear()
    assert fx.usd_inr(fetch=lambda: None)["rate"] is None


def test_diagram_has_cost_findings_regions_and_attrs(tmp_path):
    (tmp_path / "main.tf").write_text('''
resource "google_compute_instance" "vm" {
  name = "vm1"
  machine_type = "e2-micro"
  zone = "asia-south1-a"
}
resource "google_compute_address" "ip" {
  name = "ip1"
  region = "asia-south1"
}
''')
    g = build_graph(tmp_path, {"google_compute_instance.vm": (5, 7)},
                    [{"resource": "google_compute_instance.vm", "rule": "R", "severity": "WARN", "message": "m"}])
    vm = next(n for n in g["nodes"] if n["name"] == "vm")
    assert vm["cost"] == {"low": 5, "high": 7}
    assert vm["findings"][0]["severity"] == "WARN"
    assert vm["attrs"]["machine_type"] == "e2-micro"
    assert "asia-south1" in g["regions"]
    ip = next(n for n in g["nodes"] if n["name"] == "ip")
    assert ip["layer"] == "network"


def test_cap_is_set_in_rupees_and_converted_with_the_live_rate(monkeypatch):
    from agents.deployer import tools

    monkeypatch.setenv("AGENTOPS_MAX_MONTHLY_INR", "25000")
    monkeypatch.setattr(fx, "usd_inr", lambda *a, **k: {"rate": 100.0, "date": None, "stale": False})
    assert tools.max_monthly_usd() == 250.0
    # no rate known: fall back to the USD setting
    monkeypatch.setattr(fx, "usd_inr", lambda *a, **k: {"rate": None, "date": None, "stale": False})
    monkeypatch.setenv("AGENTOPS_MAX_MONTHLY_USD", "275")
    assert tools.max_monthly_usd() == 275.0
    monkeypatch.setenv("AGENTOPS_MAX_MONTHLY_INR", "0")
    assert tools.max_monthly_usd() == 275.0
