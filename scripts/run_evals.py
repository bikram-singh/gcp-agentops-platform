"""Run the agent evaluation suite.

    python -m scripts.run_evals                       # every case in evals/cases.yaml
    python -m scripts.run_evals --cases private-vm    # one or more cases
    python -m scripts.run_evals --min-pass 0.8        # exit 1 if fewer than 80% pass (default)

Calls the real agents on Vertex AI, so it costs a few cents per case. Results go to evals/results/ and, in GitHub Actions,
to the job summary.
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", help="comma-separated case ids")
    ap.add_argument("--min-pass", type=float, default=0.8, help="fraction of cases that must pass (models vary a little run to run)")
    args = ap.parse_args()
    from evals import runner

    try:
        runner.check_credentials()
    except runner.CredentialsError as exc:
        print(f"Stopped before running any case: {exc}")
        return 2
    out = Path("evals/results")
    results = runner.run_suite(args.cases.split(",") if args.cases else None, on_result=lambda rs: runner.save(rs, out))
    runner.save(results, out)
    text = runner.report(results)
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text)
    rate = sum(1 for r in results if r["passed"]) / max(1, len(results))
    return 0 if rate >= args.min_pass else 1


if __name__ == "__main__":
    sys.exit(main())
