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

### Retrieval: what was measured and what shipped (Phase 3)

Dense search alone ranked the course description above the chunk holding the actual
midterm date. A cross encoder fixed it. Pooled hit@1 went 0.631 to 0.862, MRR 0.763
to 0.916.

**BM25 was implemented, measured, and deleted.** On its own it lifted pooled hit@1 to
0.769, but combined with the reranker it changed nothing at all: dense plus rerank and
dense plus BM25 plus rerank were identical on every metric to three decimals, at
`CANDIDATE_K` of both 20 and 5. The reranker reads 20 candidates from a 25 chunk
corpus, so it sees nearly everything regardless of how the candidates were ordered.
Do not reintroduce hybrid search without a corpus large enough for candidate recall to
be the bottleneck, and numbers showing it helps.

Reranking costs roughly 12 ms to 660 ms per query on CPU. Acceptable against LLM
generation time, but it is why `RERANK_ENABLED` exists.

Still untried from the original plan: query condensing for follow up questions, and
`bge-small-en-v1.5` embeddings. Both need multi turn cases in the golden set before
they can be judged.

### The Ollama model store: fixed, but understand why it broke

**Resolved on 2026-08-03.** The canonical store is now `E:\models`, set as a persistent
User environment variable, and `llama3.2` (the default in `src/config.py` and the
README) is pulled there and verified working.

The root cause is worth remembering, because the symptoms were baffling. Models were
spread across three directories and which one Ollama used depended on how it was
launched:

| Store | Contents | When it was used |
|---|---|---|
| `E:\models` | gemma4, supergemma4-26b, now llama3.2 | what the running server actually had |
| `E:\Ollama\models` | llama3, 4.34GiB blobs | what the User env var pointed at |
| `C:\Users\user\.ollama\models` | deepseek-r1 plus an **orphaned llama3 manifest** | the binary default when no env var is set |

Two failure modes this produced:

- A manifest can exist without its weights. Such a model lists normally in `/api/tags`
  and then fails at inference with `"llama3" does not support chat` or
  `llama runner process has terminated`. Listing a model is not evidence it works.
- `ollama serve` launched from a shell without `OLLAMA_MODELS` read a different store
  than the desktop app, so the same model name resolved differently between runs.

Before blaming this codebase for a generation failure, confirm inference works:

```bash
curl -s -m 120 http://localhost:11434/api/chat \
  -d '{"model":"llama3.2","messages":[{"role":"user","content":"Reply with exactly: OK"}],"stream":false}'
```

`E:\Ollama\models` and `C:\Users\user\.ollama\models` are now unused and hold roughly
5.4GB between them. Sami can reclaim that by hand whenever he wants.

Phase 1 still adds a pluggable provider so a cloud API (Groq) removes this whole class
of problem from the demo path.

### Evaluation harness (Phase 2)

- `python -m evals.run_evals --mode retrieval` needs no LLM and no key. It is what CI
  gates on, via floors in `evals/thresholds.json`.
- The golden set validates itself. Every answerable question carries the verbatim
  sentence that answers it, and the run aborts if any evidence string is not found in
  its syllabus. A typo there would otherwise depress every score forever and look
  like a retrieval problem.
- **hit@5 within a single course is saturated at 1.000 and is not a useful signal.**
  A syllabus produces only four to six chunks at `CHUNK_SIZE = 1000`, so retrieving
  five returns nearly the whole document. That is why a pooled condition exists, where
  every question searches all 25 chunks from all five syllabi at once. Quote the
  pooled numbers when a change needs to prove itself, and treat within course hit@1
  and MRR as the secondary signal.
- Evals write to `data/eval/workspace`, redirected through `SYLLABUSAI_DATA_DIR`,
  which is set before any `src` import in `run_evals.py`. Never let an eval touch
  `data/chroma`.
- `.gitignore` uses `data/*` rather than `data/`, because git cannot re-include a
  path beneath an excluded directory. The corpus and golden set are committed, both
  vector stores are not.
- **Reading a Chroma collection in the same process that just wrote it fails
  intermittently** with `Error creating hnsw segment reader: Nothing found on disk`,
  in roughly a third of runs. Things that do NOT fix it, all tested: retrying the
  query (the failure persists for the life of the process), sharing one cached client
  between writer and reader, and writing each run into a fresh directory. A brand new
  process always reads the same data correctly.

  The fix is `reopen_chroma()` in `evals/run_evals.py`, called after the index is
  built. Chroma caches a system per persist path in `SharedSystemClient`, so dropping
  that cache plus our own handles makes the reader behave like a new process.
  Verified over eight consecutive runs with identical results.

  The drive was checked while diagnosing this and was clean (`fsutil dirty query E:`
  returned `NOT Dirty`), so it is a Chroma issue, not the USB enclosure. CI on Ubuntu
  has never hit it.

- The Groq free tier allows 100,000 tokens per day. A full 71 question e2e run needs
  roughly double that, since every question costs a generation plus a judging call.
  Use `--limit` to judge a stratified sample, and prefer `llama-3.1-8b-instant` for
  routine runs. e2e stops cleanly and keeps partial results when the quota runs out.

### Product features (Phase 4)

- **Route order matters in FastAPI.** `/ingest/pdf` must be declared before
  `/ingest/{course_id}`, or the parameterized route swallows it and tries to parse
  "pdf" as an int. A test caught this; it would have been a 422 in production.
- Extraction runs at the end of ingestion and is deliberately best effort. It never
  raises into the ingest path. `ingest_from_text(..., summarize=False)` is what the
  retrieval evals use so they do not spend an LLM call per syllabus.
- Summaries live in `data/summaries/course_<id>.json`. Re-ingesting a course
  overwrites its summary, so ingesting placeholder text destroys real extracted data.
- `KeyDate.date` is validated with `date.fromisoformat`. That rejection is the whole
  point: a date the model garbled is worse than no date, because it silently produces
  a calendar entry in the wrong year.
- Grade math lives in `src/grades.py` as pure functions and is not clamped.
  A needed score above 100 or below 0 is the honest answer, and the UI phrases it.
- Streamlit number inputs need focus, the native setter, input and change events,
  Enter, and blur before Python sees the value. Fewer events than that silently do
  nothing. Verified live: the UI matched the unit tests exactly (85.6 current,
  47.1 locked in, 95.3 needed).

### Production polish (Phase 5)

- `/metrics` is in process only: counters plus a 500 sample latency window. It
  resets when the server restarts, which is fine for its purpose and is the honest
  thing to say about it. Prometheus is the upgrade path, not a rewrite.
- Rate limiting is **off by default** so local work is never throttled, and on for
  the hosted demo where the API key belongs to the operator. slowapi keys on the
  client address and needs `request: Request` in the endpoint signature, which is
  why the pydantic body parameter is named `body` rather than `request`.
- mypy runs over `src` only. Third party modules are listed with
  `follow_imports = "skip"` rather than merely `ignore_missing_imports`, because
  mypy will otherwise read their source.
- Coverage floor is 85 percent, enforced through `pyproject.toml` so a local
  `pytest` fails the same way CI does.

### Corrupt files in the local virtualenv

Three files under `.venv/Lib/site-packages/torch/nn/utils/` are damaged: 47494
null bytes of 59782 in `prune.py`, 7751 of 11847 in `stateless.py`, and
`_named_member_accessor.py` is entirely nulls. Corruption starts at byte 4096, a
block boundary, which is the signature of a lost buffered write on the USB drive.

Everything still runs because Python loads the cached bytecode in `__pycache__`.
Clearing that cache, or changing Python version, would break torch and therefore
sentence-transformers and therefore the whole project. `fsutil dirty query E:`
returns NOT Dirty, so chkdsk has nothing to fix: chkdsk repairs metadata, not file
contents. The repair is a reinstall:

```bash
./.venv/Scripts/python.exe -m pip install --force-reinstall --no-deps \
  torch==2.10.0+cpu --index-url https://download.pytorch.org/whl/cpu
```

CI is unaffected because it installs into a fresh environment on Linux.

### Hosting (Phase 6, deployed 2026-08-04)

Live at <https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/>, on Azure
Container Apps, resource group `syllabusai`, eastus, 0.5 vCPU and 1 GiB, min replicas
zero. The Groq key is a Container Apps secret.

- **Azure for Students cannot use ACR Tasks**, so `az containerapp up --source .`
  fails with `TasksOperationsNotAllowed`. The image is built by
  `.github/workflows/publish-image.yml` and published to
  `ghcr.io/samisalah221/syllabus-ai:latest`, which must stay a **public** package or
  Container Apps cannot pull it.
- To ship a change: push to main, wait for the image workflow, then
  `az containerapp update --name syllabusai --resource-group syllabusai --image ghcr.io/samisalah221/syllabus-ai:latest`.
- The Azure CLI is not on PATH in this shell. Use
  `& "C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd"`, and do not pipe its
  output through `2>&1 | ConvertFrom-Json` in PowerShell 5.1, because a WARNING line
  gets merged into the JSON and breaks the parse.
- **`pip install torch` on Linux installs the CUDA build.** That was 3013 MB of a
  3376 MB image, for GPU runtime a CPU container never executes. Installing from the
  PyTorch CPU index first cut the image to 913 MB. Anything that increases image size
  is paid on every cold start.
- Demo summaries in `data/demo_summaries/` are baked into the image so a cold start
  costs no LLM calls. Regenerate them if the eval syllabi change.

### Verification notes

- Streamlit renders its radios and buttons as hidden inputs behind styled labels.
  Playwright clicks time out waiting for stability. Click through
  `browser_evaluate` instead, finding the element by text and calling `.click()`.
- Playwright's `fill()` does **not** work on Streamlit inputs. It sets the DOM value,
  but React never sees a change event, so the Python side keeps the old value: the
  form looks filled in the browser and submits empty. Set values through the native
  setter and dispatch the events yourself:

  ```js
  const proto = el instanceof HTMLTextAreaElement
    ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  ```

  Textareas commit on Ctrl+Enter or blur, so dispatch that too before clicking submit.
- Expander bodies (`View sources`) do not appear in `document.body.innerText` even when
  open. Assert on the API response for values like relevance scores, not the DOM.
- API errors deliberately return generic messages. When debugging a 500, read the
  server log for the traceback; the response body will not tell you anything.

### Provider and streaming notes (Phase 1)

- Generation never imports a vendor SDK directly. It goes through `get_provider()`
  in `src/llm.py`. Tests patch `src.generation.get_provider`, not `ollama`.
- `get_provider()` is `lru_cache`d, so `LLM_PROVIDER` is read once per process.
  Switching providers means restarting the server, which is why the eval harness
  and the demo set it through the environment rather than at runtime.
- `generate_answer_stream()` returns `(sources, generator)`. History is appended
  only when the generator is exhausted, so an abandoned stream does not poison the
  next turn.
- In SSE, retrieval runs before the response body starts so its failures are real
  HTTP errors. Once tokens flow the status is already sent, so later failures are
  delivered as `{"type": "error"}` events. Clients must handle both.
- Groq serves `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` among others.
  Check `GET /openai/v1/models` before assuming a model id still exists.

## Conventions

- No em dashes or en dashes anywhere: code, comments, commits, docs, UI copy. Use
  colons, commas, parentheses, periods.
- Commits are authored solely by `Sami Salah <sksalah@asu.edu>`. Never add
  Co-Authored-By or any AI attribution.
- Never push without Sami's explicit go.
- Never delete files. Move them to `.trash/` (gitignored), which Sami purges by hand.
- User-facing copy is written only after loading the `sami-writing-style` skill.
