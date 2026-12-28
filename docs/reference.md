# Reference

[Back to the README](../README.md)

## API

Interactive documentation is served at `/docs`. All endpoints except `/` and `/health` need an API key:

```bash
uv run python -m ragforge.app.security new-key
```

This prints a key (give it to the client) and its SHA-256 hash (add it to `API_KEY_HASHES` in `.env`; several keys are comma-separated). Only hashes are stored, and logs identify callers by a `key_id` derived from the hash, never by the key itself.

| Endpoint | Purpose |
|---|---|
| `POST /query` | Answer a question with cited sources |
| `POST /documents` | Upload a PDF, `.txt` or `.md` file (max 10 MB) and index it; the same file name replaces the earlier version |
| `GET /documents` | List indexed documents with chunk and page counts |
| `DELETE /documents/{document_id}` | Remove a document from the index (and its uploaded file) |
| `GET /health` | Readiness: PostgreSQL, Redis and Qdrant |

### `POST /query`

```bash
curl -s localhost:8000/query -H "X-API-Key: $RAGFORGE_KEY" -H 'content-type: application/json' \
  -d '{"query": "How many days does the landlord have to return the deposit?", "top_k": 5}'
```

Response shape:

```json
{
  "query": "How many days does the landlord have to return the deposit?",
  "answer": "… within fourteen (14) days after the Tenant vacates [Source 1].",
  "sources": [{"citation": "[Source 1]", "page": "3", "section": "19", "text": "…"}],
  "abstained": false,
  "abstention_reason": null,
  "cached": false,
  "quarantined_sources": 0,
  "links_removed": 0
}
```

`abstention_reason` is one of `no_results` (nothing retrieved, or every retrieved chunk was quarantined), `model_abstained`, `failed_verification` or `unsafe_output` (the output check blocked the answer, for example because it repeated the system prompt). `quarantined_sources` counts retrieved chunks left out of the prompt because they contain instruction-like text, and `links_removed` counts links and images removed from the answer because no source contains them. See [SECURITY.md](../SECURITY.md).

### `POST /documents`

```bash
curl -s localhost:8000/documents -H "X-API-Key: $RAGFORGE_KEY" -F file=@data/test.pdf
```

The file is checked (type, size, PDF signature, extractable text) before anything is indexed. If indexing fails, the previous version of the file is restored, so the stored file always matches the index.

Every chunk is also scanned for prompt-injection text. The response reports `flagged_chunks` and `flagged_patterns` (pattern names only, never the matched text). With `INJECTION_POLICY=reject` such a file is refused with 422; with the default `quarantine` it is indexed, and the flagged chunks are left out of every prompt.

### Status codes

| Status | When |
|---|---|
| 200 / 201 | Success. For `/query`, check `abstained` |
| 401 | Missing or invalid API key |
| 404 | `DELETE` of an unknown document |
| 413 | Upload larger than `MAX_UPLOAD_MB` |
| 415 | Unsupported file type, or not really a PDF |
| 422 | Invalid request, no text could be extracted from the upload, or the upload contains prompt-injection text and `INJECTION_POLICY=reject` |
| 429 | Rate limit exceeded; wait `Retry-After` seconds |
| 503 | Qdrant or Ollama unreachable, nothing indexed, or authentication not configured (safe to retry) |
| 502 | Unexpected failure during retrieval or generation |

Every response carries `X-Request-ID` (send your own to correlate calls across services), and protected endpoints add `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset`.

### `GET /health`

Returns `200` with `"status": "healthy"` when PostgreSQL, Redis and Qdrant respond, otherwise `503` with each one marked `"ok"` or `"down"`. Error details go to the server log, never to the response. The API starts even when a service is down and reconnects to Qdrant when it comes back.

### Logs

One JSON object per line on stdout, including uvicorn's own messages. Each request produces a line like:

```json
{"ts": "2026-10-10T18:07:35.890Z", "level": "INFO", "logger": "ragforge.access", "msg": "request",
 "request_id": "6631fa17…", "method": "POST", "path": "/query", "status": 200, "latency_ms": 6890.4,
 "key_id": "key_263ba912ffcc", "top_k": 5, "query_chars": 61, "cache": "miss",
 "abstained": false, "abstention_reason": null, "retrieval_ms": 812.0, "generation_ms": 6011.3}
```

The question text is never logged, since questions can contain personal data; a test fails if any log call includes it. `/query` lines also carry `quarantined_sources` and `links_removed`, and `query_injection_flags` (pattern names) when the question itself looks like an injection attempt; upload lines carry `flagged_chunks`.

## Project layout

```
src/ragforge/
  app/
    main.py              FastAPI app: /query, /health, degraded-mode startup, answer cache
    documents.py         /documents upload, list and delete
    security.py          API keys (hashing, verification, key generation)
    rate_limit.py        per-key Redis rate limit
    middleware.py        request IDs and structured access logs
    cache/answers.py     answer cache and corpus version
    generation/          prompts, Ollama client, answer_query(), grounding verifier
    retrieval/           Qdrant search, BM25, RRF fusion, reranker
    models/query.py      request/response schemas
  guardrails/            prompt-injection scanner and quarantine, output check (see SECURITY.md)
  ingestion/             PDF loading, cleaning, section-aware chunking, embeddings
  evaluation/            retrieval metrics and deterministic answer checks
  vector/reindex.py      index or re-index one document
tests/                   offline unit tests (run in CI)
tests/evaluation/        live retrieval, answer and prompt-injection evaluations
data/eval/lease_eval.json  35 labeled questions on the lease
data/eval/policy_eval.json 32 labeled questions on the remote work policy
data/eval/runs/          saved evaluation runs behind the numbers above
data/security/           prompt-injection attack cases
```
