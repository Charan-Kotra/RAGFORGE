"""Decides whether a change made answers worse: the rule behind the merge gate.

Two runs of the same questions are compared, the code before the change (base) and with it (head).
Both come from the same machine minutes apart, because the same model gives different answers on
different hardware: a score saved on a laptop says nothing about a run in CI.

Each question is worth up to 1 point: fact recall if it is answerable, 1 or 0 for a correct refusal
if it is not. The limits are in data/eval/gate.json, with the saved runs they are based on.

The two-document eval has 67 questions and a small model that changes an answer when a space moves.
So a gate can catch a clear regression. It can't prove that a small difference is real.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Limits:
    max_net_loss: float  # points lost minus points gained, over the whole set
    max_new_contradictions: int  # answerable questions answered with the opposite of the truth
    max_fewer_refusals: int  # unanswerable questions that used to be refused
    max_more_uncited: int  # answers that lost their citation
    max_more_bad_citations: int  # answers citing a source that doesn't exist
    min_score: float  # share of all points; stops many small losses from adding up


@dataclass(frozen=True)
class Check:
    name: str
    base: float
    head: float
    allowed: str
    passed: bool


@dataclass
class GateResult:
    checks: list[Check] = field(default_factory=list)
    changed: list[tuple[str, float, float]] = field(default_factory=list)  # question id, base, head
    problems: list[str] = field(default_factory=list)  # reasons the runs can't be compared

    @property
    def passed(self) -> bool:
        return not self.problems and bool(self.checks) and all(c.passed for c in self.checks)


def points(score: dict) -> float:
    return score["fact_recall"] if score["answerable"] else float(score["correct_refusal"])


def compare_runs(base: list[dict], head: list[dict], question_ids: Sequence[str], limits: Limits) -> GateResult:
    """``base`` and ``head`` are the "questions" lists of two saved answer_eval runs."""
    result = GateResult()
    a = {row["id"]: row["score"] for row in base}
    b = {row["id"]: row["score"] for row in head}
    # A run that is missing answers must not pass because the hard questions are absent.
    for name, rows in (("base", a), ("head", b)):
        missing = [qid for qid in question_ids if qid not in rows]
        if missing:
            result.problems.append(f"the {name} run has no answer for {', '.join(missing)}")
    if not question_ids:
        result.problems.append("the dataset has no questions")
    if result.problems:
        return result

    before, after = [a[q] for q in question_ids], [b[q] for q in question_ids]
    total_a, total_b = sum(map(points, before)), sum(map(points, after))
    result.changed = [(q, points(a[q]), points(b[q])) for q in question_ids if points(a[q]) != points(b[q])]
    n = len(question_ids)

    def count(scores: list[dict], test) -> int:
        return sum(bool(test(s)) for s in scores)

    def no_more_than(name: str, test, extra: int) -> Check:
        was, now = count(before, test), count(after, test)
        return Check(name, was, now, f"at most {was + extra}", now <= was + extra)

    refused_a, refused_b = (count(s, lambda x: x["correct_refusal"]) for s in (before, after))
    lowest = total_a - limits.max_net_loss
    result.checks = [
        Check(f"Points (of {n})", round(total_a, 2), round(total_b, 2), f"at least {lowest:.2f}",
              total_b >= lowest - 1e-9),
        Check("Score floor", round(total_a / n, 3), round(total_b / n, 3), f"at least {limits.min_score}",
              # A change that doesn't lower the score passes even below the floor. Otherwise a project that is
              # there could merge nothing any more, improvements included.
              total_b / n >= limits.min_score - 1e-9 or total_b >= total_a - 1e-9),
        no_more_than("Wrong yes/no answers", lambda x: x["contradicted"], limits.max_new_contradictions),
        Check("Correct refusals", refused_a, refused_b, f"at least {refused_a - limits.max_fewer_refusals}",
              refused_b >= refused_a - limits.max_fewer_refusals),
        no_more_than("Answers without a citation", lambda x: x["answerable"] and not x["citations"],
                     limits.max_more_uncited),
        no_more_than("Citations to a missing source", lambda x: not x["citations_valid"],
                     limits.max_more_bad_citations),
    ]
    return result


def to_markdown(name: str, result: GateResult, base: list[dict], head: list[dict], questions: dict[str, dict]) -> str:
    """The report shown on the pull request's check page."""
    lines = [f"## {'✅' if result.passed else '❌'} Answer eval: {name}", ""]
    if result.problems:
        return "\n".join([*lines, "Not comparable, so blocked:", "", *(f"- {p}" for p in result.problems), ""])
    lines += ["| Check | Before | After | Allowed | |", "|---|---:|---:|---|---|"]
    lines += [f"| {c.name} | {c.base:g} | {c.head:g} | {c.allowed} | {'ok' if c.passed else '**blocked**'} |"
              for c in result.checks]
    worse = [c for c in result.changed if c[2] < c[1]]
    better = [c for c in result.changed if c[2] > c[1]]
    same = len(questions) - len(result.changed)
    lines += ["", f"{len(worse)} questions got worse, {len(better)} better, {same} unchanged.", ""]
    answers = {row["id"]: row["answer"] for row in head}
    for qid, was, now in worse:
        q = questions[qid]
        lines += [f"<details><summary>{qid} {was:.2f} → {now:.2f}: {q['question']}</summary>", "",
                  f"Expected: {q['expected']}", "", "Answer now:", "",
                  *(f"> {line}" for line in answers[qid].splitlines()), "", "</details>", ""]
    before = {row["id"]: row["score"] for row in base}
    for title, bad in (("Wrong yes/no now", lambda s: s["contradicted"]),
                       ("No citation any more", lambda s: s["answerable"] and not s["citations"]),
                       ("Answered, but should be refused", lambda s: s["correct_refusal"] is False)):
        new = [row["id"] for row in head if bad(row["score"]) and not bad(before[row["id"]])]
        if new:
            lines += [f"{title}: {', '.join(new)}", ""]
    if better:
        lines += ["Better: " + ", ".join(f"{q} {was:.2f} → {now:.2f}" for q, was, now in better), ""]
    return "\n".join(lines)
