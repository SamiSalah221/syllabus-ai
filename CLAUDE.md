# CLAUDE.md

Guidance for Claude Code working in this repository.

## What this is

SyllabusAI: a RAG chatbot over Canvas LMS course syllabi. FastAPI backend, LangChain
plus ChromaDB for retrieval, local sentence-transformer embeddings, Ollama for
generation, a Manifest V3 Chrome extension that injects a chat widget into Canvas
pages, and a Streamlit UI.

This is a headline resume project for New Grad SWE applications. It is being upgraded
phase by phase from a minimal demo into something with measured retrieval quality, a
live demo, and a published extension. The approved plan lives at
`C:\Users\user\.claude\plans\look-into-the-current-vectorized-turing.md`.

## Commands

```bash
# from repo root, venv at .venv
./.venv/Scripts/python.exe -m ruff check src/ tests/
./.venv/Scripts/python.exe -m pytest tests/ -q
./.venv/Scripts/python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
./.venv/Scripts/python.exe -m streamlit run ui/app.py --server.port 8501 --server.headless true
```

Both `ruff check` and `pytest` must pass before every commit.

## Hard-won findings (do not relitigate)

### Chroma must be created with cosine distance

`src/store.py` passes `collection_metadata={"hnsw:space": "cosine"}` on purpose.

Chroma defaults to squared L2. LangChain then picks `_euclidean_relevance_score_fn`,
which computes `1 - distance / sqrt(2)` and returns **negative** relevance scores once
the distance exceeds sqrt(2). The Streamlit UI and the extension both display these
scores, so users saw "relevance: -0.166". It also emits a `UserWarning` on every query.

Sentence-transformer embeddings are meant to be compared with cosine anyway.

Chroma fixes the metric **at collection creation time**. Changing this setting does
nothing to collections that already exist: they must be re-ingested. `tests/test_store.py`
locks the setting in so it cannot regress silently.

### Retrieval quality is genuinely weak, and that is measured work, not a guess

With the cosine fix in place, "When is the midterm?" still ranks the course-description
chunk above the chunk that actually contains "Midterm Exam: Wednesday, March 11, 2026".
Two contributing causes: `CHUNK_SIZE = 1000` lumps Key Dates together with grading
scale, late work, and attendance into one diluted embedding, and the description chunk
matches "midterm" lexically via the grading breakdown line.

Do **not** blind-tune chunk size or retrieval settings to fix this. Phase 2 builds the
eval harness first so there is an honest baseline, then Phase 3 changes retrieval
(BM25 hybrid with reciprocal rank fusion, cross-encoder reranking, query condensing)
and keeps only what the numbers justify.

### The local Ollama install is fragmented and unreliable

Models are spread across three directories on this machine, and inference crashes
intermittently with `llama runner process has terminated`:

| Store | Contents |
|---|---|
| `E:\models` (what the official app sets via `OLLAMA_MODELS`) | gemma4 8.95GB, supergemma4-26b 15.64GB |
| `C:\Users\user\.ollama\models` (binary default) | llama3 and deepseek-r1 manifests, only 1.04GB of blobs |
| `E:\Ollama\models` | llama3 manifest, 4.34GB blobs |

Consequences seen in practice:
- `llama3.2`, the default in `src/config.py` and the README quick start, is **not
  pulled anywhere**, so the documented setup fails as written.
- `llama3` in the binary-default store has its manifest but not its weights. It lists
  fine in `/api/tags` and then fails inference with `"llama3" does not support chat`.
- Starting `ollama serve` without `OLLAMA_MODELS` reads a different store than the
  official app, so which models exist depends on how the server was launched.

When verifying generation, confirm inference actually works before blaming the code:

```bash
curl -s -m 120 http://localhost:11434/api/chat \
  -d '{"model":"<model>","messages":[{"role":"user","content":"Reply with exactly: OK"}],"stream":false}'
```

Phase 1 adds a pluggable provider so a cloud API (Groq) can bypass this entirely.

### Verification notes

- Streamlit renders its radios and buttons as hidden inputs behind styled labels.
  Playwright clicks time out waiting for stability. Click through
  `browser_evaluate` instead, finding the element by text and calling `.click()`.
- API errors deliberately return generic messages. When debugging a 500, read the
  server log for the traceback; the response body will not tell you anything.

## Conventions

- No em dashes or en dashes anywhere: code, comments, commits, docs, UI copy. Use
  colons, commas, parentheses, periods.
- Commits are authored solely by `Sami Salah <sksalah@asu.edu>`. Never add
  Co-Authored-By or any AI attribution.
- Never push without Sami's explicit go.
- Never delete files. Move them to `.trash/` (gitignored), which Sami purges by hand.
- User-facing copy is written only after loading the `sami-writing-style` skill.
