# Evaluation

[Back to the README](../README.md)

## What the experiments decided

Each change was evaluated against the previous configuration with one variable changed, and the decision rule was written down before the run.

| Change | Result | Decision |
|---|---|---|
| **Removed test leakage from prompts.** The original system prompt contained the answer to an eval question (the late-fee calculation); the grounding verifier's prompt contained another question's evidence clause and two exact model answers. | A rule written for one question makes that question's score meaningless. | Removed. [`tests/test_prompt_leakage.py`](../tests/test_prompt_leakage.py) fails if any eval question, evidence or answer appears in a prompt; it caught one more case on its first run. |
| **General prompt** replacing the rule-patched prompt | Fact recall 0.781 → 0.829; uncited answers 10 → 2 | Adopted |
| **"No hedging" prompt (clean-v2)** | "Answered but also said info was missing" 19 → 6 of 28; generation time −34%; recall 0.829 → 0.858 (noise); uncited answers 2 → 6 | Adopted, with the citation cost noted |
| **LLM grounding verifier** (second model call checks each answer) | Recall 0.829 → **0.250**: blocked 18 complete and 3 partial answers to catch 1 hallucination; +10 s per answer | **Off by default** (`GROUNDING_VERIFIER_ENABLED=false`); kept behind a flag, with per-check diagnostics, for re-testing with a stronger judge model |
| **Sensitivity check:** same configuration, source text differing only in stray spaces from PDF extraction ("th e" → "the") | Two answers changed: utilities (q05) 1.00 → 0.20, renter's insurance (q22) 1.00 → 0.50; fact recall 0.905 → 0.858. Three repeat runs were identical. | The 3B model is deterministic but sensitive to trivial input changes, so differences of 1–2 questions are treated as noise. q05's fragility was traced to a chunking defect, fixed next. |
| **Chunking fix:** recognize all numbered headings (two were missed: one with a lowercase "and", one without a trailing period), join pages before splitting into sections, keep a sentence fragment the old code dropped | Retrieval unchanged within noise (rerank Hit@1 0.93, MRR 0.96). Utilities (q05) 0.20 → 0.80, now one chunk instead of two. q28 1.00 → 0.50 and q30 1.00 → 0.00; recall 0.858 → 0.826, about one question | Adopted: it fixes lost and mislabeled text, and fixes the targeted question by the expected mechanism. The two regressions are the model choosing the wrong retrieved clause (q30's evidence was retrieved and cited). |
| **Larger model (llama3.1:8b)** | Ran out of GPU memory on an 8 GB M1; outputs were corrupted | Not measurable on this hardware; stayed on llama3.2:3b |

Run files for these comparisons are in [`data/eval/runs/`](../data/eval/runs/), and `answer_eval.py --compare A.json B.json` reproduces each question-by-question diff.

## The merge gate

Every pull request that touches the prompt, the model, retrieval or anything else the answers depend on is evaluated in CI ([`eval-gate.yml`](../.github/workflows/eval-gate.yml)). It answers all 67 questions twice, with the code before the change and with the change, and fails if the answers got worse. The check's page lists every question that lost points, with the new answer.

| Check | Fails when |
|---|---|
| Points: fact recall, or 1 for a correct refusal | more than 2 are lost, net |
| Score floor | the change lowers the score to below 0.71 (lease) or 0.59 (policy), so small losses can't add up over many changes |
| Wrong yes/no answers | there is one more |
| Correct refusals | there are two fewer |
| Answers without a citation | there are more than 4 more |
| Citations to a missing source | there is one more |

**Why both sides run every time.** The same model at temperature 0 gives different answers on different hardware, so the runs saved from a laptop can't be the baseline in CI. Both sides run on one machine, one after the other.

**Where the limits come from.** The runs in [`data/eval/runs/`](../data/eval/runs/) show how much a score moves on its own: stray spaces in the source text cost 1.3 points. The gate is tested on those runs ([`tests/test_eval_gate.py`](../tests/test_eval_gate.py)): it passes repeat runs, the space change and the changes that were adopted, and blocks the grounding verifier (15 points lost) and a return to the old prompt. The old prompt is the interesting one: against the prompt that first replaced it (`clean-3b-verifier-off`), it loses only 1.3 points, the same as noise, and is caught because 8 more answers have no citation.

**What it can't do.** A loss of one or two questions passes, because at this size it can't be told from noise. The questions are the ones the prompts were developed against, so a pass means "not worse on these", not "good".

**What it tests is what ships.** The eval runs with `--production`: the prompt, model, verifier setting and `top_k` come from the code's defaults, not from flags, so switching a default is itself a tested change. Each side runs with its own locked dependencies, so an update that changes retrieval shows up. An incomplete run fails.

**Changing the test itself.** Pull requests are judged by the limits on the base branch, so loosening one takes its own pull request. Questions can be removed only by a change that leaves the code alone, and edited labels are listed in the report. The scoring code and the workflow do come from the pull request: a change to those needs a person's eye, not a green check. The Ollama version is the same for both sides, so updating it is not tested by the gate: compare two saved runs instead.

The same check locally, before pushing (Qdrant and Ollama running):

```bash
scripts/eval_gate.sh lease       # or policy; compares your working copy with origin/main
```

## How answers are evaluated

There is no LLM judge. [`answer_checks.py`](../src/ragforge/evaluation/answer_checks.py) scores answers deterministically:

- **Fact recall.** Each answerable question has `answer_facts`: groups of acceptable phrasings (for example `["14 days", "fourteen days", "fourteen (14) days"]`). An answer earns a group when it contains any phrasing as a whole word. Recall is the share of groups found.
- **Contradiction.** `answer_must_not` lists wrong-polarity phrasings (for example "does not have to give notice"). If one appears, the answer scores zero, even if it also contains the right words.
- **Refusals** are detected per sentence: a "missing information" pattern plus a reference to the context ("not available in the provided documents"). A *correct refusal* must **lead** with the refusal, so an answer that states a made-up fact and then hedges does not count.
- **Citations.** `[Source N]` references are parsed (including "Sources 1, 2 and 5"), checked for range, and checked for whether the cited chunk contains the question's evidence.

**Guards on the evaluation itself** ([`tests/test_answer_checks.py`](../tests/test_answer_checks.py)): every question's reference answer must satisfy its own fact groups; no fact group may be satisfied by repeating the question back; a bare refusal must score zero. Every label change made after seeing model output is recorded in that question's `label_note`, with the reason. `--rescore` re-applies the current scorer to saved answers without re-running the model.

**Known limits of the scorer:** phrase matching is lexical, so "seven days" and "a week" are different unless both are listed; wrong-polarity phrasings are only caught once someone adds them to `answer_must_not`; refusal patterns are a fixed list.

## Second document

[`data/remote_work_policy.md`](../data/remote_work_policy.md) is a 13-section workplace policy written for this evaluation, in a different domain and style from the lease, with [32 labeled questions](../data/eval/policy_eval.json) (27 answerable, 5 unanswerable). It is designed to probe what the lease couldn't:

- **Two documents in one index.** With both indexed, every lease question also competes with policy chunks, and the two `cross-doc` questions ask about notice periods, which both documents have. The lease numbers in the README were measured with the lease alone.
- **Near-duplicate numbers.** 14 days appears four times (equipment return, travel booking, return-to-office notice) and 30 or 60 days twice, so `distractor` questions need the right clause, not just the right number.
- **A fact outside every section.** The effective date sits in the title block before section 1. The chunker used to drop a title block shorter than 200 characters, so p27 was unanswerable by construction; a short title block is now joined to the first section instead. The lease's chunks are byte-for-byte unchanged by this fix, so its results above still hold.

**Results** (both documents indexed: 41 chunks; single run on an Apple M1, llama3.2:3b, same settings as above). Source: [`data/eval/runs/policy-3b.json`](../data/eval/runs/policy-3b.json).

| Retrieval (27 answerable) | Hit@1 | Hit@5 | MRR | nDCG@5 | Coverage@5 | ms/query |
|---|---:|---:|---:|---:|---:|---:|
| Dense (Qdrant) | 0.93 | 1.00 | 0.95 | 0.97 | 1.00 | 10 |
| BM25 | 0.74 | 0.96 | 0.83 | 0.86 | 0.96 | <1 |
| Hybrid (RRF) | 0.85 | 1.00 | 0.92 | 0.94 | 1.00 | 9 |
| **Hybrid + rerank** (production) | **0.96** | **1.00** | **0.98** | **0.99** | **1.00** | **75** |

| Answers | Policy | Lease (README) |
|---|---:|---:|
| Mean fact recall (answerable) | 0.704 | 0.826 |
| Complete answers | 19 / 27 | 19 / 28 |
| Wrong yes/no (contradicted) | 0 / 27 | 0 / 28 |
| False refusals | **8 / 27** | 1 / 28 |
| Correct refusals (unanswerable) | 4 / 5 | 6 / 7 |
| Cited chunk contains the evidence | 15 / 16 | 23 / 24 |
| Generation time, mean | 4.6 s | 6.9 s |

What this set showed:

- **Retrieval held up with two documents in the index.** The evidence for every answerable question was in the top 5 after reranking, including both `cross-doc` questions and all seven `distractor` questions. On this set the reranker earns its latency: Hit@1 rises from 0.85 (hybrid) to 0.96, where on the 28-chunk lease alone it changed nothing.
- **The failures are the model, not the search.** All 8 lost questions are refusals ("not in the provided documents") although the evidence was retrieved for every one of them, e.g. the 5-minute screen lock (p07), the 24-hour loss report (p15) and the 20 working days abroad (p20). The 3B model refuses short factual answers here far more often than on the lease. Retrieval tuning can't fix that; the next experiments are a larger generation model and a prompt change aimed at refusals, each measured against this run.
- **The fixed chunker answered p27.** The effective date in the title block, which the old chunker dropped, is now retrieved and answered.
- **One unanswerable question was answered.** Asked whether the company pays for a coworking membership (p31), the model answered instead of refusing. The policy never covers it; the likely pull is the data security clause that mentions working from a shared workspace, a near-miss distractor worth a label note once the answer is inspected.
