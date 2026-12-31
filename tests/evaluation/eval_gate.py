"""Compare two answer_eval runs and exit 1 if the second is too much worse.

    uv run python tests/evaluation/eval_gate.py lease before.json after.json

No services needed. Both runs are scored again with the current checks and labels first, so a change
to a label or to the scorer applies to both sides. scripts/eval_gate.sh makes the two runs and calls this.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from answer_eval import score_row

from ragforge.evaluation.gate import Limits, compare_runs, to_markdown

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", choices=("lease", "policy"))
    parser.add_argument("base", type=Path, help="Run before the change.")
    parser.add_argument("head", type=Path, help="Run with the change.")
    parser.add_argument("--limits", type=Path, default=ROOT / "data" / "eval" / "gate.json")
    args = parser.parse_args()

    dataset = ROOT / "data" / "eval" / f"{args.name}_eval.json"
    questions = {q["id"]: q for q in json.loads(dataset.read_text(encoding="utf-8"))["questions"]}
    limits = Limits(**json.loads(args.limits.read_text(encoding="utf-8"))[args.name])

    runs = []
    for path in (args.base, args.head):
        rows = [r for r in json.loads(path.read_text(encoding="utf-8"))["questions"] if r["id"] in questions]
        for row in rows:
            row.setdefault("candidate_answer", row["answer"])
            score_row(questions[row["id"]], row)
        runs.append(rows)

    result = compare_runs(*runs, list(questions), limits)
    report = to_markdown(args.name, result, runs[1], questions)
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
