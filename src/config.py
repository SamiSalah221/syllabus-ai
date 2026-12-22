import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Canvas LMS
CANVAS_API_URL = os.getenv("CANVAS_API_URL", "")
CANVAS_API_KEY = os.getenv("CANVAS_API_KEY", "")

# LLM provider: "ollama" runs locally and is the default so the project works
# with no API keys. "openai_compat" targets any OpenAI-compatible endpoint
# (Groq, Gemini, OpenAI itself) and is what the hosted demo uses.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").strip().lower()

# Ollama
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

# Embedding model (local, runs via sentence-transformers)
EMBEDDING_MODEL = "all-MiniLM-L6-v2"

# LLM (local, runs via Ollama)
LLM_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
LLM_TEMPERATURE = 0.1

# OpenAI-compatible provider
OPENAI_COMPAT_BASE_URL = os.getenv("OPENAI_COMPAT_BASE_URL", "https://api.groq.com/openai/v1")
OPENAI_COMPAT_API_KEY = os.getenv("OPENAI_COMPAT_API_KEY", "")
OPENAI_COMPAT_MODEL = os.getenv("OPENAI_COMPAT_MODEL", "openai/gpt-oss-120b")

# What to try when the configured model is gone. Groq retired
# llama-3.3-70b-versatile and llama-3.1-8b-instant on 2026-08-16, which took the
# hosted deployment down for five days: the model name was a default in this
# file and nothing noticed. A provider that answers on a smaller model is worth
# far more than one that returns a 500 with the right model name in the log.
OPENAI_COMPAT_MODEL_FALLBACKS = [
    name.strip()
    for name in os.getenv("OPENAI_COMPAT_MODEL_FALLBACKS", "openai/gpt-oss-20b").split(",")
    if name.strip()
]


def active_model_name() -> str:
    """The model that the configured provider will actually use."""
    return OPENAI_COMPAT_MODEL if LLM_PROVIDER == "openai_compat" else LLM_MODEL

# Chunking
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

# How much syllabus to send when extracting dates and grading. Roughly 4,000
# tokens, which stays under the per minute limits free tiers impose. A real
# syllabus can exceed that, and a truncated extraction is better than none.
EXTRACTION_MAX_CHARS = int(os.getenv("EXTRACTION_MAX_CHARS", "16000"))

# Retrieval
RETRIEVAL_K = 5


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# Chunks the dense search hands to the reranker. Wider than RETRIEVAL_K so a
# chunk the embeddings rank poorly still gets read by the cross encoder.
# Measured: 20 beats 5 on pooled hit@1, 0.862 against 0.831.
CANDIDATE_K = int(os.getenv("CANDIDATE_K", "20"))

# A question over several courses pools candidates from all of them and reranks
# once, so the pool is what costs CPU. The cross encoder measured about 150 ms of
# CPU per full size chunk on one laptop core, which is nearer 300 ms on the half
# vCPU in production: 30 is about half as much again as a single course question,
# and still leaves two candidates each at the fifteen course limit.
MAX_COURSES = 15
# The free tier allows 8,000 tokens a minute per model for the whole deployment,
# so a question over every course cannot be allowed to grow with the timetable.
MULTI_PROMPT_TOKENS = int(os.getenv("MULTI_PROMPT_TOKENS", "2500"))
MULTI_CANDIDATE_K = int(os.getenv("MULTI_CANDIDATE_K", "30"))

# A cross encoder scores the question and chunk together instead of comparing two
# independent embeddings, which is slower but much better at ranking.
RERANK_ENABLED = _flag("RERANK_ENABLED", True)
RERANK_MODEL = os.getenv("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")

# Paths
# SYLLABUSAI_DATA_DIR lets a separate workspace be used for evaluation runs and
# for the hosted demo, so neither can disturb a real vector store.
DATA_DIR = Path(os.getenv("SYLLABUSAI_DATA_DIR", str(Path(__file__).parent.parent / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# API
API_HOST = "0.0.0.0"
API_PORT = 8000

# Request limits. Generous for real use, small enough that a single request
# cannot tie the process up.
MAX_QUESTION_CHARS = int(os.getenv("MAX_QUESTION_CHARS", "2000"))
MAX_SYLLABUS_CHARS = int(os.getenv("MAX_SYLLABUS_CHARS", "200000"))

# Course ids for the syllabi that ship with the project.
#
# The band is narrow on purpose. It used to be "anything from 800000 up", which
# was wrong in a way that would have locked real students out: Canvas course ids
# at a large university run to six and seven digits, so a real course can easily
# sit above 800000, and treating the whole range as reserved meant refusing it.
# Only the handful of ids actually used by the bundled syllabi are special, and
# even inside the band a student's own course wins over the demo (see
# src/tenancy.py).
DEMO_COURSE_BASE = 800_000
DEMO_COURSE_SPAN = 100

# Deployment modes. The two flags are independent and the hosted deployment sets
# both:
#
#   neither          local development. One namespace, no quotas, no demo page.
#   DEMO_MODE        the bundled syllabi are preloaded and served read only, and
#                    / serves the demo page.
#   HOSTED_MODE      extension users may ingest and chat in their own namespace,
#                    with per install quotas and a global token budget.
#   both             what runs in production: a public demo anyone can try, plus
#                    real students using their own courses.
DEMO_MODE = _flag("DEMO_MODE", False)
HOSTED_MODE = _flag("HOSTED_MODE", False)

# How many per install collections may exist at once. The server is deliberately
# stateless (clients re-ingest from their own cache when data is missing), so
# evicting the least recently touched course is invisible to users and keeps a
# 1 GiB container from filling up.
MAX_TENANT_COLLECTIONS = int(os.getenv("MAX_TENANT_COLLECTIONS", "300"))

# Daily budget, hosted mode only. The free tier this runs on allows 200,000
# tokens a day across every user at once for the gpt-oss models (it was 100,000
# on the retired llama models), so the ceiling is real and shared. The other
# limits that bite are 8,000 tokens a minute and 30 requests a minute, which is
# why the provider retries once on a short 429 rather than failing the request.
#
# A chat turn costs roughly 2,000 tokens (system prompt, five retrieved chunks,
# some history, the answer) and an extraction costs roughly 4,500. The global
# budget therefore buys somewhere around 80 to 110 questions a day in total.
# That is tens of active students, not thousands, and pretending otherwise would
# just mean the key dies at noon instead of degrading politely. The default is
# held below the real ceiling so an under estimate cannot cross it.
GLOBAL_DAILY_TOKEN_BUDGET = int(os.getenv("GLOBAL_DAILY_TOKEN_BUDGET", "180000"))
INSTALL_DAILY_CHATS = int(os.getenv("INSTALL_DAILY_CHATS", "15"))

# A student has five or six courses and will re-read a syllabus when it changes,
# so this has to clear that comfortably. It was 4, which is fewer courses than a
# normal timetable: the first person to try it ran out before finishing their own
# semester, and the panel told them to come back tomorrow. The global ceiling is
# what actually protects the key; this only stops one browser looping.
INSTALL_DAILY_INGESTS = int(os.getenv("INSTALL_DAILY_INGESTS", "25"))

# How long a readiness answer is trusted. /ready runs a real generation, which is
# the only thing that would have caught the retired model, so it has to be cheap
# to call often and impossible to use as a way to spend the budget.
READY_TTL_SECONDS = int(os.getenv("READY_TTL_SECONDS", "600"))

# Rate limiting. Off by default so local development is never throttled, and on
# for the hosted demo where the API key is the operator's.
RATE_LIMIT_ENABLED = _flag("RATE_LIMIT_ENABLED", DEMO_MODE or HOSTED_MODE)
CHAT_RATE_LIMIT = os.getenv("CHAT_RATE_LIMIT", "10/minute" if DEMO_MODE else "30/minute")
INGEST_RATE_LIMIT = os.getenv("INGEST_RATE_LIMIT", "10/minute")
