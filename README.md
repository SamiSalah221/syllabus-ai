# SyllabusAI

[![CI](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml)
[![coverage](https://img.shields.io/badge/coverage-86%25-brightgreen)](https://github.com/SamiSalah221/syllabus-ai/actions/workflows/ci.yml)
[![pooled hit@1](https://img.shields.io/badge/pooled%20hit%401-0.862-blue)](#evaluation)
[![license](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)
[![live demo](https://img.shields.io/badge/demo-live-success)](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)

> Never read a syllabus again. Just ask SyllabusAI.

A RAG-powered chatbot that connects to **Canvas LMS**, ingests your course syllabi, and lets you ask natural language questions like:

- "When is the midterm?"
- "What's the late homework policy?"
- "How much is the final exam worth?"
- "Do I need the textbook?"

Instead of digging through a 15-page PDF or emailing your professor, just ask.

**Local by default.** No API keys, no cloud services, nothing leaves your machine.
If you would rather not run a model on your own hardware, point it at any
OpenAI compatible API instead and change nothing else.

Answers stream token by token, so you start reading before the model has finished
thinking, and every answer comes with the passage it was drawn from.

**[Try it now](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)**, no install and no account.
It sleeps when nobody is using it, so the first question may take a moment while it wakes up.

[![The demo, answering a question about a syllabus with its sources and key dates](docs/demo.png)](https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/)


## Architecture

```mermaid
flowchart TB
    subgraph clients [Ways in]
        ext[Chrome extension<br/>on Canvas pages]
        ui[Streamlit app]
        web[Demo page]
    end

    api[FastAPI backend]

    subgraph ingest [Ingestion, once per course]
        src[Canvas page, PDF, or pasted text]
        chunk[Chunker]
        embed[MiniLM embeddings]
        store[(ChromaDB<br/>cosine)]
        extract[Structured extraction<br/>dates, grading, policies]
    end

    subgraph answer [Answering, once per question]
        dense[Dense search<br/>top 20 candidates]
        rerank[Cross encoder rerank<br/>top 5]
        gen[LLM<br/>Ollama or any OpenAI compatible API]
    end

    clients --> api
    api --> src --> chunk --> embed --> store
    src --> extract
    api --> dense
    store --> dense --> rerank --> gen
    gen -->|tokens over SSE| clients
    rerank -->|cited passages| clients
    extract -->|calendar file| clients
```

Retrieval is two stages on purpose: dense search casts a wide net, then a cross
encoder reorders what it found. That second stage is what took pooled hit@1 from
0.631 to 0.862, and the [Evaluation](#evaluation) section has the rest of the table.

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
| Frontend | Chrome Extension + Streamlit |
| CI/CD | GitHub Actions |
| Container | Docker |

## Quick Start

### Prerequisites

- Python 3.11+
- [Ollama](https://ollama.com/) installed and running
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

### 5. Start the Streamlit UI (in a new terminal)

```bash
streamlit run ui/app.py
```

### 6. Open http://localhost:8501

## Chrome Extension (Recommended)

The Chrome extension injects a chat widget directly into Canvas LMS course pages, so there is no need to switch tabs.

The extension reads only the syllabus page of the Canvas course you are looking at,
and sends it to the backend address you configure, which defaults to your own
computer. The full statement is in
[the privacy policy](https://samisalah221.github.io/syllabus-ai/privacy.html).

To build the store package: `python scripts/package_extension.py`. It refuses to
build if the manifest declares a permission nothing calls, or a description over the
store's limit.

### Install the Extension

1. Open `chrome://extensions` in Chrome
2. Enable **Developer mode** (toggle in top-right)
3. Click **Load unpacked** and select the `extension/` folder
4. The SyllabusAI icon appears in your toolbar

### Usage

1. Make sure Ollama and the backend are running (steps 1 and 4 above)
2. Navigate to any Canvas course page (`*.instructure.com/courses/*`)
3. Click the floating chat button in the bottom-right corner
4. The extension auto-fetches and ingests the course syllabus on first open
5. Ask questions about your syllabus directly within Canvas

**No Canvas API token needed.** The extension uses your existing Canvas session to fetch the syllabus.

Click the extension icon in the toolbar to configure the backend URL or check connection status.

### Docker

```bash
docker-compose up --build
```

- API: http://localhost:8000
- UI: http://localhost:8501

> Note: Ollama must be running on the host. The containers connect to it via `host.docker.internal:11434`.

### Without a Canvas account

1. Start Ollama, the API, and the UI
2. In the sidebar, choose "Upload or paste syllabus"
3. Upload a syllabus PDF, or paste the text
4. Ask away

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check |
| GET | `/metrics` | Request counts, error rate, latency percentiles |
| GET | `/courses` | List Canvas courses, or the bundled ones in demo mode |
| POST | `/ingest/{course_id}` | Ingest syllabus from Canvas |
| POST | `/ingest/text` | Ingest pasted syllabus text |
| POST | `/ingest/pdf` | Ingest a syllabus from an uploaded PDF |
| GET | `/courses/{id}/summary` | Key dates, grading breakdown, policies |
| GET | `/courses/{id}/deadlines.ics` | Every deadline as a calendar file |
| POST | `/chat` | Ask a question, get the whole answer at once |
| POST | `/chat/stream` | Ask a question, get sources then answer tokens over SSE |

## Beyond questions and answers

Some things about a syllabus are more useful as structured data than as answers to
one question at a time. At ingestion the whole syllabus goes to the model once, and
comes back as dates, grading weights, and policies, validated with pydantic so a
malformed date is rejected rather than quietly turned into a calendar entry in the
wrong year. A reply that does not validate gets one retry with the error attached.

- **Upload a PDF.** Most syllabi are handed out as PDFs, so Canvas is optional.
  Rejects files over 10 MB or 100 pages, and says plainly when a PDF is a scan with
  no text layer.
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
evenly across categories, generating and judging with `llama-3.1-8b-instant`:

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

## Try it without installing anything

`DEMO_MODE=1` runs the same code as a read only deployment: Canvas and ingestion are
closed, and the only courses are the five syllabi that ship with the project, which
are the same ones the retrieval numbers below were measured on.

It is deployed at
<https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io/>, and runs the
same way locally:

```bash
DEMO_MODE=1 LLM_PROVIDER=openai_compat uvicorn src.api:app --port 8000
# then open http://localhost:8000
```

`docs/DEPLOY.md` covers putting it on a free Hugging Face Space, including what to do
about cold starts and the cost of reranking on a single CPU.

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
OPENAI_COMPAT_MODEL=llama-3.3-70b-versatile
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

The Streamlit UI and the Chrome extension both consume this and fall back to `/chat`
if streaming is unavailable.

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
│   ├── canvas_client.py    Canvas API integration
│   ├── ingestion.py        Chunking and indexing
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
│   ├── demo.py             Read only public deployment
│   └── config.py           Settings, all overridable by environment
├── evals/                  Golden set runner, metrics, LLM judge, thresholds
├── data/eval/              Five syllabi and 71 golden questions
├── extension/              Manifest V3 Chrome extension
├── ui/app.py               Streamlit interface
├── static/index.html       Demo page, no build step
├── scripts/                Extension packaging
├── tests/                  139 tests
├── docs/                   Deployment, store listing, privacy policy
├── DECISIONS.md            Why it is built this way, including what was removed
└── CLAUDE.md               Notes for whoever works on this next
```

## Reading further

- [DECISIONS.md](DECISIONS.md) covers why each choice was made, what the numbers
  were, and what got deleted for failing to earn its place.
- [docs/DEPLOY.md](docs/DEPLOY.md) covers putting the demo on a free host.
- [CLAUDE.md](CLAUDE.md) holds the findings that would otherwise be rediscovered the
  hard way.

## License

MIT
