"""Check live pricing against the real Cloud Billing Catalog. Run on your machine after `gcloud auth application-default login`.

    python -m scripts.check_pricing

It prints, for every `live:` mapping in policies/cost_assumptions.yaml, the SKU it matched (or that it found none and
which similar SKUs exist), so a wrong match can be fixed in the YAML. Needs the Cloud Billing API enabled on your project.
"""
import re
import sys
import warnings

import yaml

from agents.finops import pricing
from agents.finops.tools import ASSUMPTIONS


def main() -> int:
    warnings.filterwarnings("ignore")
    region = "asia-south1"
    data = yaml.safe_load(ASSUMPTIONS.read_text(encoding="utf-8"))
    bad = 0
    for rtype, spec in data["resources"].items():
        live = spec.get("live")
        if not live:
            continue
        try:
            found = pricing.find_sku(live["service"], live["sku"], region)
        except Exception as exc:  # noqa: BLE001
            print(f"{rtype}: ERROR {type(exc).__name__}: {str(exc)[:160]}")
            bad += 1
            continue
        if found:
            lo, hi, note = pricing.monthly_range(live, found)
            print(f"{rtype}: OK  USD {lo}-{hi} per month  <- {found['description']} ({found['price']:.5g}/{found['unit']})")
        else:
            bad += 1
            print(f"{rtype}: NO MATCH for /{live['sku']}/ in {live['service']}. Similar SKUs:")
            sid = pricing.service_id(live["service"])
            words = [w for w in re.sub(r"[^A-Za-z ]", " ", live["sku"]).split() if len(w) > 4]
            shown = 0
            for s in pricing._pages(f"services/{sid}/skus", "skus", {"currencyCode": "USD", "pageSize": 5000}):
                d = s.get("description", "")
                if any(w.lower() in d.lower() for w in words) and shown < 25:
                    shown += 1
                    print("    ", d, s.get("serviceRegions"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
