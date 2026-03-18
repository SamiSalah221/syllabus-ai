import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Canvas LMS
CANVAS_API_URL = os.getenv("CANVAS_API_URL", "")
CANVAS_API_KEY = os.getenv("CANVAS_API_KEY", "")

# Ollama
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

# Embedding model (local, runs via sentence-transformers)
EMBEDDING_MODEL = "all-MiniLM-L6-v2"

# LLM (local, runs via Ollama)
LLM_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
LLM_TEMPERATURE = 0.1

# Chunking
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

# Retrieval
RETRIEVAL_K = 5

# Paths
DATA_DIR = Path(__file__).parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)

# API
API_HOST = "0.0.0.0"
API_PORT = 8000
