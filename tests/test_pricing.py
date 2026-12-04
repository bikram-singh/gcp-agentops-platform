import json

import pytest

from agents.common import config
from agents.finops import pricing
from agents.finops import tools as finops
from tests.test_security_rules import GOOD

SKUS = [
    {"description": "Standard Storage Mumbai", "serviceRegions": ["asia-south1"],
     "pricingInfo": [{"pricingExpression": {"usageUnit": "GiBy.mo", "tieredRates": [
         {"startUsageAmount": 0, "unitPrice": {"units": "0", "nanos": 0}},
         {"startUsageAmount": 5, "unitPrice": {"units": "0", "nanos": 23000000}}]}}]},
    {"description": "Standard Storage Iowa", "serviceRegions": ["us-central1"],
     "pricingInfo": [{"pricingExpression": {"usageUnit": "GiBy.mo", "tieredRates": [
         {"startUsageAmount": 0, "unitPrice": {"units": "0", "nanos": 20000000}}]}}]},
]


def fake_fetch(path, key, params):
    return SKUS


def test_first_nonzero_tier_in_the_right_region(monkeypatch):
    monkeypatch.setattr(pricing, "service_id", lambda n: "X")
    f = pricing.find_sku("Cloud Storage", "^Standard Storage", "asia-south1", fetch=fake_fetch)
    assert f == {"price": 0.023, "unit": "GiBy.mo", "description": "Standard Storage Mumbai"}
    assert pricing.find_sku("Cloud Storage", "^Archive", "asia-south1", fetch=fake_fetch) is None


def test_monthly_range_handles_hourly_and_monthly_units():
    lo, hi, note = pricing.monthly_range({"qty_low": 0, "qty_high": 100}, {"price": 0.023, "unit": "GiBy.mo", "description": "d"})
    assert (lo, hi) == (0, 2.3) and "live price" in note
    lo, hi, _ = pricing.monthly_range({"qty_low": 1, "qty_high": 1}, {"price": 0.025, "unit": "h", "description": "d"})
    assert lo == hi == 18.25


def test_live_price_is_cached_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    spec = {"service": "S", "sku": "k"}
    calls = []

    def finder(*a):
        calls.append(1)
        return {"price": 1.0, "unit": "mo", "description": "d"}

    assert pricing.live_price(spec, "r", now=1000, finder=finder)["price"] == 1.0
    assert pricing.live_price(spec, "r", now=1500, finder=finder)["price"] == 1.0 and len(calls) == 1
    assert pricing.live_price(spec, "r", now=1000 + pricing.TTL + 1, finder=finder) and len(calls) == 2

    def boom(*a):
        raise RuntimeError("api down")

    other = {"service": "S2", "sku": "k"}
    assert pricing.live_price(other, "r", now=1, finder=boom) is None
    # stale value is used if the refresh fails
    assert pricing.live_price(spec, "r", now=1000 + 3 * pricing.TTL, finder=boom)["price"] == 1.0


def test_estimate_uses_live_price_and_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_LIVE_PRICING", "true")
    d = tmp_path / "r1"
    d.mkdir()
    (d / "main.tf").write_text('resource "google_storage_bucket" "b" {\n  name = "b"\n  location = "ASIA-SOUTH1"\n}\n')
    monkeypatch.setattr(finops.pricing, "live_price", lambda spec, region: None)
    base = finops.estimate_cost("r1")
    assert base["items"][0]["source"] == "estimate" and base["live_priced"] == 0
    monkeypatch.setattr(finops.pricing, "live_price", lambda spec, region: {"price": 0.02, "unit": "GiBy.mo", "description": "Std"})
    live = finops.estimate_cost("r1")
    assert live["items"][0]["source"] == "live" and live["total_high"] == 2.0 and live["live_priced"] == 1
    monkeypatch.setenv("AGENTOPS_LIVE_PRICING", "false")
    assert finops.estimate_cost("r1")["items"][0]["source"] == "estimate"


def test_live_price_is_looked_up_for_the_designs_own_region(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_LIVE_PRICING", "true")
    d = tmp_path / "r2"
    d.mkdir()
    (d / "main.tf").write_text('variable "region" {\n  default = "europe-west1"\n}\n'
                               'resource "google_storage_bucket" "b" {\n  name = "b"\n  location = var.region\n}\n')
    seen = []
    monkeypatch.setattr(finops.pricing, "live_price", lambda spec, region: seen.append(region))
    out = finops.estimate_cost("r2")
    assert seen == ["europe-west1"] and out["priced_for_region"] == "europe-west1"
    (d / "main.tf").write_text('resource "google_storage_bucket" "b" {\n  name = "b"\n}\n')
    assert finops.estimate_cost("r2")["priced_for_region"] == "asia-south1"
