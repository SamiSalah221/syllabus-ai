# SyllabusAI

[![CI](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml)
[![coverage](https://img.shields.io/badge/coverage-91%25-brightgreen)](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml)
[![pooled hit@1](https://img.shields.io/badge/pooled%20hit%401-0.862-blue)](#evaluation)
[![license](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)
[![live demo](https://img.shields.io/badge/demo-live-success)](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)

> Every answer is already in the syllabus. Finding it is the annoying part.

A chat panel on your Canvas course pages. Ask the questions you would otherwise
scroll for:

- "When is the midterm?"
- "What's the late homework policy?"
- "How much is the final exam worth?"
- "Do I need the textbook?"

Every answer arrives with the passage of the syllabus it came from, so you can
check it, and it says it does not know rather than inventing a date.

**Install the extension and it works.** No account, no API key, nothing to run on
your own machine. It reads the syllabus of whichever course you are looking at,
takes the due dates from Canvas itself, and keeps your syllabus in your browser
rather than on a server.

It is free, and it runs on a free plan, so there is a daily limit on questions
shared across everyone using it. When it runs out it says when it resets, and the
dates, the calendar export, and the grade calculator keep working regardless.

**[Try the demo](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)**
first if you would rather not install anything. It sleeps when nobody is using it,
so the first question may take a moment while it wakes up.

[![The demo, answering a question about a syllabus with its sources and key dates](docs/demo.png)](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)


## Architecture

```mermaid
flowchart TB
    subgraph clients [Ways in]
        ext[Chrome extension<br/>on Canvas pages]
        web[Demo page]
    end

    api[FastAPI backend]

    subgraph ingest [Ingestion, once per course]
        src[Canvas page, PDF, or pasted text]
        chunk[Chunker]
        embed[MiniLM embeddings]
        store[(ChromaDB<br/>cosine, namespaced per install)]
        extract[Structured extraction<br/>grading, policies]
        dates[Canvas due dates<br/>merged over extracted ones]
    end

    subgraph answer [Answering, once per question]
        dense[Dense search<br/>top 20 candidates]
        rerank[Cross encoder rerank<br/>top 5]
        gen[LLM<br/>Ollama or any OpenAI compatible API]
    end

    clients --> api
    api --> src --> chunk --> embed --> store
    src --> extract --> dates
    api --> dense
    store --> dense --> rerank --> gen
    gen -->|tokens over SSE| clients
    rerank -->|cited passages| clients
    dates -->|key dates, calendar file| clients
```

Retrieval is two stages on purpose: dense search casts a wide net, then a cross
encoder reorders what it found. That second stage is what took pooled hit@1 from
0.631 to 0.862, and the [Evaluation](#evaluation) section has the rest of the table.

The hosted deployment holds nothing it cannot lose. It sleeps when nobody is using
it and its index goes with it, so the extension keeps the syllabus and sends it
again when the server says it has never heard of the course. Rebuilding costs no
model call, because the client hands back the facts that were extracted the first
time. [DECISIONS.md](DECISIONS.md) explains why that beat mounting a disk.

## Tech Stack

| Component | Tool |
|-----------|------|
| Canvas Integration | `canvasapi` |
| RAG Framework | LangChain |
| Vector Store | ChromaDB |
| Embeddings | `all-MiniLM-L6-v2` (local, via sentence-transformers) |
| Reranking | `cross-encoder/ms-marco-MiniLM-L-6-v2` (local, CPU) |
| LLM | Ollama locally, or any OpenAI compatible API (Groq, Gemini, OpenAI) |
| Backend | FastAPI |
| Frontend | Chrome extension (Manifest V3) |
| CI/CD | GitHub Actions |
| Container | Docker |

## Running your own

Nothing below is needed to use SyllabusAI: install the extension and it works.
This is for running the whole thing yourself, which is worth doing if you want
your coursework never to leave your machine, or if you are here to read the code.

### Prerequisites

- Python 3.11+
- [Ollama](https://ollama.com/) installed and running, or an API key for any
  OpenAI compatible provider
- (Optional) A Canvas LMS API token

### 1. Install Ollama and pull a model

```bash
# Install from https://ollama.com, then:
ollama pull llama3.2
```

### 2. Clone and install

```bash
git clone https://github.com/SamiSalah221/syllabus-ai.git
cd syllabus-ai
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure environment

```bash
cp .env.example .env
# Edit .env if needed (defaults work for local setup)
```

### 4. Start the API server

```bash
uvicorn src.api:app --reload
```

### 5. Load the extension

Chrome, `chrome://extensions`, developer mode on, "Load unpacked", pick
`extension/`. Open a Canvas course and the panel is there. There is no second
interface to start: the extension is the interface.

## The Chrome extension

This is how the thing is meant to be used. It puts the chat panel on your Canvas
course pages, so there is no tab to switch to and nothing to set up.

### Installing it

1. Open `chrome://extensions` in Chrome
2. Enable **Developer mode**, top right
3. Click **Load unpacked** and choose the `extension/` folder
4. Open a Canvas course and click the button in the bottom right corner

That is the whole setup. It talks to the hosted server by default, so there is no
account to make, no key to paste, and nothing to run locally.

**No Canvas API token needed.** It reads the page you are already signed in to.

If your university hosts Canvas at its own address rather than on
`instructure.com`, open the extension's popup while you are on that site and press
the button to turn it on there. Chrome asks once, for that site only.

### What happens on first open

The panel reads the syllabus of the course you are on, and any files attached to
that page, because instructors usually write a welcome and a schedule on the page
and attach the document that answers everything else. The page text is kept
alongside the file rather than replaced by it. Due dates come straight from
Canvas. Then it answers questions, lists the dates, exports them as a calendar
file, and fills in the grade calculator from your actual Canvas scores so you can
see what you need on what is left.

Once a course has been read, the refresh button asks why you are refreshing,
because the two reasons want different work. A syllabus that changed just needs
reading again. An answer that is missing needs every attachment opened, including
the one nothing could have guessed was part of the syllabus. The deeper search is
not the default, because it costs more time and more of the shared daily
allowance.

Your grades are read from Canvas and stay in your browser. They are never sent to
the server or to the model: that arithmetic runs in the page.

Your syllabus is kept in your browser. The server holds a copy only while it is
answering and discards it when it goes to sleep, at which point your browser
quietly sends it again. The full statement is in
[the privacy policy](https://samisalah221.github.io/syllabus-ai/privacy.html).

### Pointing it somewhere else

The popup has an advanced section for running your own server, which is what the
rest of this README is about. There is also a field for your own Groq key, which
means your questions run on your quota instead of the shared daily one.

To build the store package: `python scripts/package_extension.py`. It strips the
local test addresses out of the manifest it writes, and refuses to build if the
manifest declares a permission nothing calls or a description over the store's
limit.

### Docker

```bash
docker-compose up --build
```

- API: http://localhost:8000

> Note: Ollama must be running on the host. The containers connect to it via `host.docker.internal:11434`.

### Without a Canvas account

`scripts/mock_canvas.py` serves a fake Canvas on port 8100, with the bundled
syllabi, weighted assignment groups and graded submissions. Point the extension
at it and everything works with no school account:

```bash
python scripts/mock_canvas.py
```

Or post a syllabus straight to the API:

```bash
curl -X POST http://localhost:8000/ingest/text \
  -H "Content-Type: application/json" \
  -d '{"course_id": 1, "course_name": "CSE 310", "syllabus_text": "..."}'
```

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Is the container up. Cheap, and not enough on its own |
| GET | `/ready` | Does the model actually answer. 503 when it does not |
| GET | `/metrics` | Request counts, error rate, latency percentiles |
| GET | `/courses` | List Canvas courses, or the bundled ones in demo mode |
| POST | `/ingest/{course_id}` | Ingest syllabus from Canvas |
| POST | `/ingest/text` | Ingest pasted syllabus text |
| POST | `/ingest/pdf` | Ingest one or more uploaded syllabus files, plus the page text |
| GET | `/courses/{id}/summary` | Key dates, grading breakdown, policies |
| GET | `/courses/{id}/deadlines.ics` | Every deadline as a calendar file |
| POST | `/chat` | Ask a question, get the whole answer at once |
| POST | `/chat/stream` | Ask a question, get sources then answer tokens over SSE |

Two headers matter on a hosted deployment and are ignored anywhere else.
`X-Install-Id` is a UUID the extension generates once, and `X-Canvas-Host` is the
Canvas hostname; together they decide which namespace a request reads and writes.
Without them a caller can still read the bundled demo courses, which is how the
demo page works. `X-LLM-Key` is optional and runs the request on the caller's own
provider quota.

Two responses are worth knowing about. A missing course returns
`404 {"code": "no_course_data"}`, which tells a client to re-ingest rather than to
show an error. A quota refusal returns `429 {"code": ..., "retry_at": ...}` so a
client can say when it clears.

## Beyond questions and answers

Some things about a syllabus are more useful as structured data than as answers to
one question at a time. At ingestion the whole syllabus goes to the model once, and
comes back as dates, grading weights, and policies, validated with pydantic so a
malformed date is rejected rather than quietly turned into a calendar entry in the
wrong year. A reply that does not validate gets one retry with the error attached.

- **Upload a PDF.** Most syllabi are handed out as PDFs, so Canvas is optional.
  Several files can be sent at once, along with the text of the page they were
  attached to. Rejects files over 10 MB or 100 pages, and says plainly when a PDF
  is a scan with no text layer.
- **Export every deadline.** `deadlines.ics` imports into Google Calendar, Apple
  Calendar, or Outlook. Event ids are stable, so re-importing an updated file updates
  the events instead of duplicating them.
- **Work out what you need.** Enter the scores you already have and the grade
  calculator says what average the remaining work has to hit. It does not clamp the
  answer: if a target needs 112 percent on the final, it says so.

Extraction is best effort by design. A model that is slow, unreachable, or bad at
JSON will not stop a student from asking questions, which is the part that matters.

## Evaluation

Retrieval quality is measured, not asserted. A golden set of 71 questions spans five
syllabi written to differ structurally: dense prose, a week by week table, a
policy heavy online course, a lab course with a hard prerequisite on passing lab, and
a sparse project based course.

Every question carries the exact sentence from the syllabus that answers it. A
retrieval is a hit when that sentence appears in a retrieved chunk, compared with
whitespace and case normalized so line wrapping cannot cause a false miss. Six
questions are deliberately unanswerable, because refusing to invent an answer is part
of the job.

The dataset validates itself before any measurement runs. If an evidence string does
not appear verbatim in the syllabus it points at, the run aborts rather than quietly
scoring a miss forever.

```bash
# Retrieval only. No LLM, no API key, runs on CPU. This is what CI gates on.
python -m evals.run_evals --mode retrieval

# Compare a change against a previous run
python -m evals.run_evals --mode retrieval --baseline evals/results/baseline_retrieval.json

# Add generated answers judged for faithfulness, correctness, and refusal
LLM_PROVIDER=openai_compat python -m evals.run_evals --mode e2e
```

### Results

Two conditions are reported. Searching within one course is what the product does.
Searching the whole corpus at once is harder, and it exists because a single syllabus
only produces four to six chunks, so retrieving five of them is nearly free and
hit@5 pins to 1.000 with no room to show whether a change helped. The pooled numbers
are the ones worth arguing about.

| Retrieval | Within course hit@1 | MRR | Pooled hit@1 | Pooled MRR |
|---|---|---|---|---|
| Dense only, the starting point | 0.846 | 0.913 | 0.631 | 0.763 |
| Dense plus BM25, fused with RRF | 0.908 | 0.943 | 0.769 | 0.853 |
| **Dense plus cross encoder rerank** | **0.939** | **0.964** | **0.862** | **0.916** |
| Dense plus BM25 plus rerank | 0.939 | 0.964 | 0.862 | 0.916 |

What shipped is the third row. The fourth row is why.

### BM25 was built, measured, and removed

Hybrid search was a real gain on its own, pooled hit@1 from 0.631 to 0.769. Then the
cross encoder went in on top of it and the numbers stopped moving: dense plus rerank
and dense plus BM25 plus rerank scored **identically on every metric in both
conditions**, down to three decimal places.

The reason is that the reranker reads the top 20 candidates, and this corpus only has
25 chunks. Whatever order the candidates arrive in, the cross encoder sees nearly all
of them and sorts them itself. Narrowing the candidate pool to 5 to force a real
choice did not separate the two either.

So BM25 was removed along with its dependency, its cache, and its invalidation logic.
It might well earn its place on a corpus large enough that candidate recall is the
bottleneck, but that is a hypothesis, and shipping complexity on a hypothesis is how
a codebase rots.

### What reranking costs

Retrieval goes from about 12 ms to about 660 ms per query on CPU, measured over
repeated queries with the model already loaded. That is a large multiple and a small
absolute number next to the seconds an LLM spends generating, so it is on by default.
`RERANK_ENABLED=false` turns it off for a deployment that cannot spare the CPU, and
`CANDIDATE_K` trades accuracy for time: 5 candidates instead of 20 costs 0.031 pooled
hit@1 and reranks four times fewer pairs.

Weakest slice, pooled: grading questions at 0.700 hit@1, where several courses all
have a "Final Exam: 30 percent" line and the retriever has to pick the right course's.

### Answer quality

Generated answers are judged for whether every claim is supported by the retrieved
context, whether the answer matches the expected one, and whether the model declines
when the syllabus genuinely does not say. Measured over a 20 question sample spread
evenly across categories, generating and judging with `llama-3.1-8b-instant`
(retired by the provider on 2026-08-16, so these are a record of that run
rather than of the model serving today):

| Metric | Score |
|---|---|
| Faithfulness | 0.819 |
| Correctness | 0.906 |
| Refusal accuracy | 1.000 |

Refusal accuracy is the reassuring one: on every question the syllabus could not
answer, the model said so instead of inventing a date. Faithfulness at 0.819 is the
number with the most room left, and it is the one Phase 3 is aimed at.

CI enforces floors from `evals/thresholds.json` on every push, so a change that
quietly degrades retrieval fails the build rather than shipping.

## The two modes a deployment can run

`DEMO_MODE=1` preloads the five syllabi that ship with the project and serves the
demo page at `/`. They are the same syllabi the retrieval numbers below were
measured on, and they cannot be overwritten by anyone.

`HOSTED_MODE=1` lets extension users index their own courses, each in their own
namespace, with a daily budget on top.

The deployment at
<https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/> runs **both**:
the demo has to keep working for anyone who lands on the URL while real students
use their own courses. Locally that is:

```bash
DEMO_MODE=1 HOSTED_MODE=1 LLM_PROVIDER=openai_compat uvicorn src.api:app --port 8000
# then open http://localhost:8000
```

Setting neither, which is the default, gives the original single user behaviour:
one namespace, no quotas, no demo page.

`docs/DEPLOY.md` covers hosting it, including which free tiers have enough memory,
what to do about cold starts, and the cost of reranking on a single CPU.

## Running it in front of other people

Defaults are tuned for running this on your own machine. A few things change when
someone else can reach it.

- `GET /metrics` reports request counts, error rate, and p50, p95, and max latency
  over the last 500 requests. In process and reset on restart, which is enough to
  answer why something felt slow without adding a monitoring stack.
- Every response carries an `X-Request-ID`, and every request is logged with its
  method, path, status, and duration, so a slow or failed request can be found.
- `RATE_LIMIT_ENABLED=true` turns on per client limits, 30 chats and 10 ingests a
  minute by default. Off locally, on wherever the API key belongs to whoever is
  paying for it.
- Questions are capped at 2,000 characters and pasted syllabi at 200,000, so one
  request cannot tie up the process.

## Choosing a model

Generation sits behind a small provider interface (`src/llm.py`), so the rest of the
code never knows which backend is answering. Two are built in.

### Local, through Ollama (the default)

Nothing leaves your machine. Set the model in `.env`:

```bash
LLM_PROVIDER=ollama
OLLAMA_MODEL=llama3.2       # Default, 3B params, fast
# OLLAMA_MODEL=llama3.1     # 8B params, better answers
# OLLAMA_MODEL=mistral      # 7B params, good alternative
# OLLAMA_MODEL=phi3         # 3.8B params, lightweight
```

### Any OpenAI compatible API

Useful when you want better answers than your laptop can produce, or when you are
running this somewhere without a GPU. Groq has a free tier and is the default host.

```bash
LLM_PROVIDER=openai_compat
OPENAI_COMPAT_BASE_URL=https://api.groq.com/openai/v1
OPENAI_COMPAT_API_KEY=your_key_here
OPENAI_COMPAT_MODEL=openai/gpt-oss-120b
```

The same settings work for Gemini or OpenAI: change the base URL, the key, and the
model name.

## Streaming

`POST /chat/stream` returns server sent events. Sources arrive first, so citations
can render before a single word of the answer exists, then tokens follow.

```
data: {"type": "sources", "sources": [...]}
data: {"type": "token", "content": "The"}
data: {"type": "token", "content": " final"}
data: [DONE]
```

The Chrome extension consumes this and falls back to `/chat` if streaming is
unavailable.

## Getting a Canvas API Token

1. Log in to your Canvas instance
2. Go to **Account** > **Settings**
3. Scroll to **Approved Integrations**
4. Click **+ New Access Token**
5. Copy the token to your `.env` file

## Running Tests

```bash
pytest tests/ -v
```

## Project Structure

```
syllabus-ai/
├── src/
│   ├── api.py              FastAPI endpoints, timing, rate limits
│   ├── tenancy.py          Whose syllabus is whose, without accounts
│   ├── budget.py           Daily token ceiling and per install quotas
│   ├── canvas_client.py    Canvas API integration
│   ├── ingestion.py        Chunking and indexing
│   ├── merge.py            Canvas due dates over model guesses
│   ├── store.py            Chroma collections and the embedding model
│   ├── retrieval.py        Dense search, then reranking
│   ├── ranking.py          Cross encoder
│   ├── generation.py       Prompt assembly, answers and streams
│   ├── llm.py              Provider interface, Ollama and OpenAI compatible
│   ├── extraction.py       Dates, grading, and policies as structured data
│   ├── calendar_export.py  Deadlines as an .ics file
│   ├── grades.py           What you need on what is left
│   ├── pdf.py              PDF text extraction with limits
│   ├── observability.py    Counters and latency percentiles
│   ├── demo.py             The bundled syllabi a visitor can try
│   └── config.py           Settings, all overridable by environment
├── evals/                  Golden set runner, metrics, LLM judge, thresholds
├── data/eval/              Five syllabi and 71 golden questions
├── extension/              Manifest V3 Chrome extension
├── static/index.html       Demo page, no build step
├── scripts/                Extension packaging, and a fake Canvas to test against
├── tests/                  pytest, with a coverage floor of 85 percent
├── docs/                   Engineering notes, deployment, store listing, privacy policy
├── DECISIONS.md            Why it is built this way, including what was removed
└── CLAUDE.md               Short briefing and rules for working on it
```

## Reading further

- [DECISIONS.md](DECISIONS.md) covers why each choice was made, what the numbers
  were, and what got deleted for failing to earn its place.
- [docs/DEPLOY.md](docs/DEPLOY.md) covers putting the demo on a free host.
- [docs/ENGINEERING_NOTES.md](docs/ENGINEERING_NOTES.md) holds what broke, how it
  was proved, and what changed, including the outage and the bugs only real Canvas
  could show.

## License

MIT
