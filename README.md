# SyllabusAI

> Never read a syllabus again -- just ask SyllabusAI.

A RAG-powered chatbot that connects to **Canvas LMS**, ingests your course syllabi, and lets you ask natural language questions like:

- "When is the midterm?"
- "What's the late homework policy?"
- "How much is the final exam worth?"
- "Do I need the textbook?"

Instead of digging through a 15-page PDF or emailing your professor, just ask.

**Runs 100% locally** -- no API keys, no cloud services, no data leaves your machine.

<!-- ![Demo GIF](demo.gif) -->

## Architecture

```
Canvas Course Page (*.instructure.com/courses/*)
  │
  ├── Chrome Extension (content script)
  │   ├── Extracts course_id from URL
  │   ├── Fetches syllabus using session cookies (no API token needed)
  │   └── Injects floating chat widget into Canvas pages
  │
  └── Service Worker (background.js)
      └── Proxies requests to local backend
            │
            ▼
      FastAPI Backend (localhost:8000)
        ├── Ingestion ──> Chunker ──> Embeddings ──> ChromaDB
        └── Chat ──> Retriever ──> LLM (Ollama) ──> Answer
```

## Tech Stack

| Component | Tool |
|-----------|------|
| Canvas Integration | `canvasapi` |
| RAG Framework | LangChain |
| Vector Store | ChromaDB |
| Embeddings | `all-MiniLM-L6-v2` (local, via sentence-transformers) |
| LLM | Ollama (`llama3.2` by default) |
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

### 6. Open http://localhost:8501 and start chatting!

## Chrome Extension (Recommended)

The Chrome extension injects a chat widget directly into Canvas LMS course pages -- no need to switch tabs.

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

**No Canvas API token needed** -- the extension uses your existing Canvas session to fetch the syllabus.

Click the extension icon in the toolbar to configure the backend URL or check connection status.

### Docker

```bash
docker-compose up --build
```

- API: http://localhost:8000
- UI: http://localhost:8501

> Note: Ollama must be running on the host. The containers connect to it via `host.docker.internal:11434`.

### Demo without Canvas

You can try SyllabusAI without a Canvas account:

1. Start Ollama, the API, and the UI
2. In the sidebar, select "Paste syllabus text"
3. Paste any syllabus text and click "Ingest"
4. Start asking questions!

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check |
| GET | `/courses` | List Canvas courses |
| POST | `/ingest/{course_id}` | Ingest syllabus from Canvas |
| POST | `/ingest/text` | Ingest pasted syllabus text |
| POST | `/chat` | Ask a question |

## Using a different model

You can use any Ollama model by setting `OLLAMA_MODEL` in your `.env`:

```bash
# Examples:
OLLAMA_MODEL=llama3.2       # Default, 3B params, fast
OLLAMA_MODEL=llama3.1       # 8B params, better quality
OLLAMA_MODEL=mistral        # 7B params, good alternative
OLLAMA_MODEL=phi3           # 3.8B params, lightweight
```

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
│   ├── canvas_client.py    # Canvas API integration
│   ├── ingestion.py        # Document chunking + embedding
│   ├── retrieval.py        # Vector similarity search
│   ├── generation.py       # LLM answer generation (Ollama)
│   ├── config.py           # Settings
│   └── api.py              # FastAPI endpoints
├── extension/              # Chrome extension (Canvas integration)
│   ├── manifest.json       # Manifest V3 config
│   ├── content.js          # Injected chat widget on Canvas pages
│   ├── content.css         # Chat widget styles
│   ├── background.js       # Service worker (API proxy)
│   ├── popup.html/js/css   # Extension popup (settings)
│   └── icons/              # Extension icons
├── ui/
│   └── app.py              # Streamlit chat interface
├── tests/                  # pytest test suite
├── Dockerfile
├── docker-compose.yml
└── .github/workflows/ci.yml
```

## License

MIT
