# RAGForge

A retrieval-augmented generation (RAG) service that answers questions about documents with cited sources, built to be **measured**, not demoed. It runs fully locally: Qdrant for vectors, BM25 for keywords, a cross-encoder reranker, and a 3B-parameter model through Ollama.

The main retrieval and prompt decisions come with the experiment behind them, including two features that were removed or turned off because the evaluation showed they hurt.

![tests](https://github.com/Charan-Kotra/RAGForge/actions/workflows/tests.yml/badge.svg)

## Architecture

```mermaid
flowchart LR
    Q[Question] --> E[Embed query<br/>bge-small-en-v1.5]
    Q --> B[BM25<br/>keyword search]
    E --> D[Qdrant<br/>dense search]
    D -- top 30 --> F[Reciprocal Rank Fusion]
    B -- top 30 --> F
    F -- top 30 --> R[Cross-encoder rerank<br/>ms-marco-MiniLM-L-6-v2]
    R -- top 5 --> S[Injection scan<br/>quarantine flagged chunks]
    S --> G[llama3.2:3b via Ollama<br/>answer with Source N citations]
    G --> O[Output check<br/>unknown links, prompt echo]
    O --> V{Grounding verifier<br/>off by default}
    V --> A[Answer + sources +<br/>abstained / abstention_reason]
```

**Ingestion:** PDF → text cleaning → pages joined → section-aware chunking (numbered legal sections are kept whole when they fit in 1,000 characters, otherwise split with 150 characters of overlap; each chunk records its start and end page) → embeddings → Qdrant. Joining pages first keeps a clause that continues onto the next page in one chunk. The document ID is a hash of the file's contents, so re-indexing the same file from any path replaces its chunks instead of duplicating them.

**Abstention is a field, not a phrase.** `/query` returns `abstained` and `abstention_reason` (`no_results`, `model_abstained`, `failed_verification` or `unsafe_output`), so clients and the evaluation never guess from the answer's wording.

**Prompt-injection defence:** retrieved chunks that contain instructions aimed at the model ("ignore all previous instructions", chat-template markers, text hidden in invisible Unicode) are left out of the prompt, and links or images the sources do not contain are removed from the answer, so a poisoned document cannot send the reader to a phishing page or leak data through an image URL. Twelve attack cases are tested offline in CI, with no false positives on either evaluation document or on 417 saved model answers. Threat model, controls and known gaps: [SECURITY.md](SECURITY.md).

**Merge gate:** a pull request that changes the prompt, the model or retrieval is evaluated in CI on all 67 questions, before and after the change on the same machine, and can't be merged if the answers got worse. [The rule and where its limits come from](docs/evaluation.md#the-merge-gate).

**API layer:** every request passes through a request-ID middleware that writes one JSON log line per request. Protected endpoints then check the API key (`X-API-Key`, stored only as SHA-256 hashes) and a per-key rate limit in Redis. `/query` checks a Redis answer cache, keyed by a hash of the normalized question and invalidated whenever the indexed content changes. Redis problems never take the API down: rate limiting and caching fail open, with a warning in the log.

## Results

Evaluation set: one 4-page residential lease (28 chunks), **35 hand-labeled questions**: 28 answerable, 7 deliberately unanswerable. Each question is tagged with the failure mode it probes (paraphrase, vocabulary gap, multi-clause, calculation, distractor, …). All numbers are single runs on an Apple M1 MacBook Air; with 28 questions, **one question is about 0.036 of any rate**, so small differences are noise.

### Retrieval (no LLM involved; candidate pool 10)

Measured on the shipped document. Run it with `uv run python tests/evaluation/retrieval_eval.py`.

| Strategy | Hit@1 | Hit@5 | MRR | nDCG@5 | Coverage@5 | ms/query |
|---|---:|---:|---:|---:|---:|---:|
| Dense (Qdrant) | 0.82 | 1.00 | 0.90 | 0.92 | 0.99 | 12 |
| BM25 | 0.71 | 0.93 | 0.81 | 0.81 | 0.93 | <1 |
| Hybrid (RRF) | 0.93 | 1.00 | 0.96 | 0.95 | 0.99 | 9 |
| **Hybrid + rerank** (production) | **0.93** | **1.00** | **0.96** | **0.95** | **0.99** | **88** |

*Coverage@5* is the share of a question's required evidence found in the top 5 chunks, the metric that matters for multi-part questions. BM25 alone is weakest on paraphrase (0.71) and vocabulary-gap (0.75) questions, as expected for keyword matching. Hybrid beats either retriever alone. Reranking shows no measurable gain over plain hybrid on this 28-chunk document, at about 10× the latency; it stays because it does help on the second document, where Hit@1 goes from 0.85 (hybrid) to 0.96 ([results](docs/evaluation.md#second-document)).

### Answers (production path: retrieval → generation, verifier off)

| Metric | llama3.2:3b |
|---|---:|
| Mean fact recall (answerable) | **0.826** |
| Complete answers | 19 / 28 |
| Wrong yes/no (contradicted) | 0 / 28 |
| False refusals | 1 / 28 |
| Correct refusals (unanswerable) | 6 / 7 |
| Citations pointing to a real source | 35 / 35 |
| Cited chunk contains the evidence | 23 / 24 |
| Answerable questions with no citation | 4 / 28 |
| Generation time, mean | 6.9 s |
| Retrieval time, mean (incl. rerank) | 1.8 s |

Source: [`data/eval/runs/clean-v2-3b-chunking-v2.json`](data/eval/runs/clean-v2-3b-chunking-v2.json). Generation is deterministic at temperature 0: three repeated runs of the previous configuration produced identical answers and scores ([1](data/eval/runs/clean-v2-3b-sample-lease.json), [2](data/eval/runs/clean-v2-3b-sample-lease-2.json), [3](data/eval/runs/clean-v2-3b-sample-lease-3.json)); only timings vary, with machine load.

### Second document

On a [remote work policy](data/remote_work_policy.md) with 32 questions and both documents indexed, Hit@1 was 0.96, but the 3B model wrongly refused 8 of 27 answerable questions although the evidence had been retrieved. Details are in [docs/evaluation.md](docs/evaluation.md#second-document).

## More detail

- [Evaluation](docs/evaluation.md): what each experiment decided, how answers are scored, second document
- [Reference](docs/reference.md): API, status codes, logs, project layout
- [Security](SECURITY.md): threat model, prompt-injection defences, how they are tested, known gaps

## Known failures and limitations

Remaining failures in the baseline run, by cause:

- **Model capability (3B):** refuses the late-fee calculation it has the facts for (q06); invents "quiet hours" from the landlord's entry hours (q35); answers the move-out question from the move-in clause although the move-out clause was retrieved and cited (q30); drops part of some multi-part answers (q05's $60 charge, q21, q22, q25, q28's late fee).
- **Retrieval:** the "last 60 days" entry clause ranks outside the top 5 for "all conditions under which the landlord can enter" (q04); widening the candidate pool did not fix it.
- **Operational:** indexing an upload runs inside the request (about 2 s for this document; large files would need a background job). The rate limit uses fixed one-minute windows, so a client can burst up to twice the limit across a window boundary. If Redis is down, requests are served without rate limiting or caching, and running API workers notice re-indexing only once Redis is back.

**Scope:** two short documents and 67 questions. That is enough to catch regressions and large effects, not to claim small differences.

## Running it

Requirements: Docker, [Ollama](https://ollama.com) running on the host (it uses the host's GPU), and for local development Python 3.13 with [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env
ollama pull llama3.2:3b
uv run python -m ragforge.app.security new-key   # put the printed hash in API_KEY_HASHES in .env
```

### With Docker (everything except Ollama)

```bash
docker compose up -d --build
docker compose ps                                 # wait until ragforge-api is "healthy"
export RAGFORGE_KEY=rf_...                        # the key printed above
curl -s localhost:8000/documents -H "X-API-Key: $RAGFORGE_KEY" -F file=@data/test.pdf
```

The API container reaches Ollama on the host through `host.docker.internal`. The first query or upload downloads the embedding and reranking models (a few hundred MB) into a volume, so later starts are fast. Uploaded files are kept in the `uploads` volume.

### Locally

```bash
docker compose up -d postgres redis qdrant
uv sync --frozen
uv run python -m ragforge.vector.reindex data/test.pdf
uv run uvicorn ragforge.app.main:app --port 8000
```

### Tests

```bash
uv run pytest -q
```

All tests run offline, without Docker, Ollama or model downloads. The same suite runs in [GitHub Actions](.github/workflows/tests.yml) on every push. One opt-in end-to-end test, [`tests/test_integration.py`](tests/test_integration.py), calls the live stack; run it with `RAGFORGE_RUN_INTEGRATION=1 uv run pytest -q tests/test_integration.py`.

### Evaluations (need Qdrant and Ollama)

```bash
scripts/eval_gate.sh lease       # is my change worse than main? the check CI runs
uv run python tests/evaluation/retrieval_eval.py
uv run python tests/evaluation/answer_eval.py --json data/eval/runs/my-run.json

# second document: index it next to the lease, then run each set
uv run python -m ragforge.vector.reindex data/remote_work_policy.md
uv run python tests/evaluation/retrieval_eval.py --dataset data/eval/policy_eval.json
uv run python tests/evaluation/answer_eval.py --dataset data/eval/policy_eval.json --json data/eval/runs/policy-3b.json
uv run python tests/evaluation/answer_eval.py --compare data/eval/runs/A.json data/eval/runs/B.json

# prompt injection: 12 attack cases, 4 configurations (no Qdrant needed)
uv run python tests/evaluation/injection_eval.py --json data/eval/runs/injection-3b.json
```

`answer_eval.py` options: `--production` (what the API uses), `--model`, `--prompt {clean,clean-v2,clean-v2-guarded}`, `--verifier {on,off}`, `--top-k`, `--num-ctx`, `--only q04 q06`, `--verbose`, `--rescore RUN.json`. A full run takes about 5 minutes on an M1 MacBook Air.

### Configuration

Settings come from environment variables or `.env` (see [`.env.example`](.env.example)):

| Setting | Default | Meaning |
|---|---|---|
| `API_KEY_HASHES` | *(empty)* | Comma-separated SHA-256 hashes of valid keys. Empty means protected endpoints return 503 |
| `AUTH_ENABLED` | `true` | `false` disables authentication (local development only) |
| `RATE_LIMIT_PER_MINUTE` | `30` | Requests per key per minute; `0` disables |
| `ANSWER_CACHE_TTL_SECONDS` | `3600` | How long answers are cached; `0` disables |
| `MAX_UPLOAD_MB` / `UPLOAD_DIR` | `10` / `data/uploads` | Upload size limit and storage folder |
| `LOG_FORMAT` / `LOG_LEVEL` | `json` / `INFO` | `text` for human-readable logs |
| `OLLAMA_MODEL` | `llama3.2:3b` | Generation model |
| `GROUNDING_VERIFIER_ENABLED` | `false` | See the verifier experiment above |
| `INJECTION_POLICY` | `quarantine` | `quarantine`, `reject` (also refuse such uploads) or `off`; see [SECURITY.md](SECURITY.md) |

The embedding model and vector size must match the Qdrant collection; changing the embedding model means re-indexing into a new collection.

## Security and data

- `data/test.pdf` is a real lease form with **fictional names and address**; rent, dates and clauses are unchanged so the labeled questions stay valid.
- `data/remote_work_policy.md` describes a fictional company and was written for the evaluation.
- Never commit `.env`, API keys or private documents. `.env.example` holds local development defaults only.
- API keys are stored only as hashes and compared in constant time. Without configured keys the API fails closed.
- Uploads are limited in size and type, stored under a sanitized name inside `UPLOAD_DIR`, and never executed.
- Retrieved chunks are scanned for prompt injection and answers are checked for unknown links and prompt leaks; see [SECURITY.md](SECURITY.md) for the threat model and known gaps.
- Not included: TLS (terminate it at a reverse proxy), key rotation beyond editing `API_KEY_HASHES`, and per-key permissions. Put it behind a reverse proxy before exposing it to the internet.

## License

MIT, see [LICENSE](LICENSE).
