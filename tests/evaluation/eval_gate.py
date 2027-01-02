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


def questions_in(path: Path) -> dict[str, dict]:
    return {q["id"]: q for q in json.loads(path.read_text(encoding="utf-8"))["questions"]}


def limits_for(name: str, head: Path, base: Path | None) -> Limits:
    """The base branch's values win, so a pull request can't loosen the limits it is judged by. A limit that is
    new in the pull request applies at once, and one that no longer exists is ignored."""
    values = json.loads(head.read_text(encoding="utf-8"))[name]
    old = json.loads(base.read_text(encoding="utf-8")).get(name, {}) if base else {}
    return Limits(**values | {k: v for k, v in old.items() if k in values})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", choices=("lease", "policy"))
    parser.add_argument("base", type=Path, help="Run before the change.")
    parser.add_argument("head", type=Path, help="Run with the change.")
    parser.add_argument("--dataset", type=Path, help="Default: data/eval/<name>_eval.json.")
    parser.add_argument("--base-dataset", type=Path, help="The dataset before the change, to see what was edited.")
    parser.add_argument("--limits", type=Path, default=ROOT / "data" / "eval" / "gate.json")
    parser.add_argument("--base-limits", type=Path, help="The limits before the change. They win.")
    parser.add_argument("--answers-code-unchanged", action="store_true",
                        help="Nothing that makes answers has changed, so questions may be removed.")
    args = parser.parse_args()

    questions = questions_in(args.dataset or ROOT / "data" / "eval" / f"{args.name}_eval.json")
    limits = limits_for(args.name, args.limits, args.base_limits)

    runs = []
    for path in (args.base, args.head):
        rows = [r for r in json.loads(path.read_text(encoding="utf-8"))["questions"] if r["id"] in questions]
        for row in rows:
            row.setdefault("candidate_answer", row["answer"])
            score_row(questions[row["id"]], row)
        runs.append(rows)

    result = compare_runs(*runs, list(questions), limits)
    old = questions_in(args.base_dataset) if args.base_dataset else questions
    removed = [qid for qid in old if qid not in questions]
    if removed and not args.answers_code_unchanged:
        result.problems.append(f"this change removes questions ({', '.join(removed)}) and also changes how answers are "
                               "made; do one at a time, so that a question can't leave with what it would have caught")
    report = to_markdown(args.name, result, *runs, questions)
    if edited := [qid for qid, q in questions.items() if qid in old and q != old[qid]]:
        report += f"\nThis change also edits the labels of these questions: {', '.join(edited)}. Check them by eye.\n"
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
