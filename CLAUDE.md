# CLAUDE.md

Guidance for Claude Code working in this repository.

## What this is

SyllabusAI: a free Chrome extension that reads a student's Canvas syllabus and
answers questions with the passage each answer came from. No account, no API key,
nothing to run. A FastAPI server does the reading and answering: ChromaDB with
local MiniLM embeddings, a cross encoder reranker, and a hosted model through an
OpenAI compatible API (Ollama locally).

| Where | What |
|---|---|
| `extension/` | The product. `content.js` is the panel on Canvas pages, `background.js` the service worker that does every network call, `lib/` the pure functions, which are the tested part |
| `src/` | The server. `api.py` routes, `tenancy.py` and `budget.py` for many students on one key, `extraction.py` for dates and grading, `documents.py` for PDF and Word |
| `scripts/mock_canvas.py` | A stand in for Canvas. It serves files from its own origin, so it cannot reproduce a download problem: check those on real Canvas |
| `evals/` | Retrieval and answer quality, gated in CI |
| `docs/ENGINEERING_NOTES.md` | What broke, how it was proved, what changed. Read the entry before touching that area |
| `docs/DEPLOY.md`, `DECISIONS.md` | How it ships, and why it is shaped this way |

## Commands

```bash
# from repo root, venv at .venv
./.venv/Scripts/python.exe -m ruff check src tests evals scripts
./.venv/Scripts/python.exe -m mypy
./.venv/Scripts/python.exe -m pytest tests/ -q
node --test extension/tests/*.test.js
./.venv/Scripts/python.exe scripts/package_extension.py
./.venv/Scripts/python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

All but the last must pass before every commit. The full pytest run takes about
six minutes in one process and under one when split across three.

## Rules, each learned the hard way

- **Content scripts obey CORS even with host permissions.** Canvas redirects every
  file to another host, so downloads happen in the service worker.
- **An older server answers 422, not 404, to a route it does not have**, because
  `/ingest/{course_id}` matches anything. `/ingest/files` and `/ingest/pdf` stay
  declared before it.
- **Never let an attachment fail quietly.** Check by asking something only the
  attachment can answer, not by reading the status line.
- **Canvas group weights need not total 100.** Normalise by the weights in play.
- **Canvas dates and scores beat anything a model extracted.** Grades never leave
  the browser: not in an ingest, not to the model, not stored on the server.
- **`/health` does not mean it works.** It stayed green through five days of every
  question failing. Use `/ready` or `scripts/smoke_deployment.py`.
- **Deploys need `--revision-suffix`.** Without it the command reports success and
  changes nothing. Afterwards check for something only the new code answers.
- **Anything that writes Chroma collections and reads them in the same process
  calls `reopen_chroma()`.**
- **The server keeps nothing worth keeping.** It scales to zero and loses its disk;
  the extension rebuilds a course from its own cache. No shared volume.
- **Look at the pixels.** Panels that the DOM called visible were not. Screenshot
  every interface change.
- **BM25 was measured and removed.** Do not bring it back without a corpus large
  enough for it to matter and numbers that say so.
- **Models write dates with typographic spaces.** Flatten them before comparing.

## Conventions

- No em dashes or en dashes anywhere: code, comments, commits, docs, UI copy. Use
  colons, commas, parentheses, periods.
- Commits are authored solely by Sami Salah. No AI attribution.
- Never push or deploy without Sami's explicit go.
- Never delete files. Move them to `.trash/` (gitignored), which Sami purges by hand.
- User-facing copy is written only after loading the `sami-writing-style` skill.
