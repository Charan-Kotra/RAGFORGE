"""The merge gate, tested on runs this project really made: it has to let noise through and stop the
changes that were bad."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from ragforge.core.config import Settings
from ragforge.evaluation.gate import Limits, compare_runs

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "eval" / "runs"
LIMITS = {k: Limits(**v) for k, v in json.loads((ROOT / "data" / "eval" / "gate.json").read_text()).items() if k != "why"}


def load_script(name):
    folder = str(ROOT / "tests" / "evaluation")
    sys.path.insert(0, folder)
    try:
        spec = importlib.util.spec_from_file_location(name, f"{folder}/{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(folder)


def gate(monkeypatch, name, base, head) -> int:
    monkeypatch.setattr(sys, "argv", ["eval_gate.py", name, str(base), str(head)])
    return load_script("eval_gate").main()


@pytest.mark.parametrize("base, head, why", [
    ("clean-v2-3b-sample-lease", "clean-v2-3b-sample-lease-2", "the same code twice"),
    ("clean-v2-3b-reindexed-rescored", "clean-v2-3b-sample-lease", "stray spaces in the source text"),
    ("clean-v2-3b-sample-lease", "clean-v2-3b-chunking-v2", "the chunking fix, which was adopted"),
    ("clean-3b-verifier-off", "clean-v2-3b", "the prompt in use now, which was adopted"),
])
def test_noise_and_accepted_changes_pass(monkeypatch, base, head, why) -> None:
    assert gate(monkeypatch, "lease", RUNS / f"{base}.json", RUNS / f"{head}.json") == 0, why


@pytest.mark.parametrize("base, head, why", [
    ("clean-3b-verifier-off", "clean-3b-verifier-on", "the verifier blocked 21 good answers"),
    ("clean-3b-verifier-off", "current-3b", "going back to the old prompt"),
])
def test_changes_known_to_be_bad_are_blocked(monkeypatch, capsys, base, head, why) -> None:
    assert gate(monkeypatch, "lease", RUNS / f"{base}.json", RUNS / f"{head}.json") == 1, why
    assert "**blocked**" in capsys.readouterr().out


def row(qid, recall=1.0, **score):
    return {"id": qid, "score": {"answerable": True, "fact_recall": recall, "contradicted": False,
                                 "correct_refusal": None, "citations": [1], "citations_valid": True} | score}


def refusal(qid, correct=True):
    return row(qid, None, answerable=False, correct_refusal=correct, citations=[])


IDS = [f"q{i}" for i in range(30)]
GOOD = [row(q) for q in IDS]


def failed(result):
    return [c.name for c in result.checks if not c.passed]


def test_one_wrong_yes_no_is_enough() -> None:
    head = [row("q0", 0.0, contradicted=True), *GOOD[1:]]
    assert failed(compare_runs(GOOD, head, IDS, LIMITS["lease"])) == ["Wrong yes/no answers"]


def test_two_lost_refusals_are_blocked_and_one_is_not() -> None:
    base = [refusal("q0"), refusal("q1"), *GOOD[2:]]
    one = [refusal("q0", False), *base[1:]]
    two = [refusal("q0", False), refusal("q1", False), *base[2:]]
    assert compare_runs(base, one, IDS, LIMITS["lease"]).passed
    assert "Correct refusals" in failed(compare_runs(base, two, IDS, LIMITS["lease"]))


def test_small_losses_cannot_add_up_past_the_floor() -> None:
    low = [row(q, 0.72) for q in IDS]
    lower = [row(q, 0.70) for q in IDS]       # 0.6 points in total: under the net limit
    assert failed(compare_runs(low, lower, IDS, LIMITS["lease"])) == ["Score floor"]


@pytest.mark.parametrize("base, head", [(GOOD, GOOD[:-1]), (GOOD[:-1], GOOD), ([], [])])
def test_an_incomplete_run_is_blocked(base, head) -> None:
    result = compare_runs(base, head, IDS, LIMITS["lease"])
    assert not result.passed and result.problems


def test_nothing_to_compare_is_not_a_pass() -> None:
    assert not compare_runs([], [], [], LIMITS["lease"]).passed


def test_production_mode_follows_the_defaults_in_the_code(monkeypatch, tmp_path) -> None:
    """A change of default prompt or verifier must be what gets evaluated."""
    module = load_script("answer_eval")
    seen = {}

    def fake(settings, query, **kwargs):
        seen.update(kwargs)
        raise SystemExit

    settings = Settings(_env_file=None, ollama_model="another-model", grounding_verifier_enabled=True)
    monkeypatch.setattr(module, "answer_query", fake)
    monkeypatch.setattr(module, "SYSTEM_PROMPT", "a new default prompt")
    monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["answer_eval.py", "--production", "--no-warmup"])
    with pytest.raises(SystemExit):
        module.main()
    assert (seen["system_prompt"], seen["model"], seen["verify"]) == ("a new default prompt", "another-model", True)


def test_env_example_matches_the_defaults_the_gate_tests() -> None:
    """Deployments copy .env.example. If it named another model, the gate would test the wrong one."""
    example = dict(line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines()
                   if "=" in line and not line.startswith("#"))
    for name in ("ollama_model", "embedding_model", "grounding_verifier_enabled", "injection_policy"):
        assert example[name.upper()].lower() == str(Settings.model_fields[name].default).lower(), name
