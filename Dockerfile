# Hosted demo image.
#
# Runs on anything that takes a Dockerfile: Azure Container Apps, Google Cloud
# Run, Hugging Face Spaces. It listens on $PORT, defaulting to 7860 because that
# is what Spaces expects, and runs as a non root user because several hosts
# require it.
#
# The embedding and reranking models are baked in at build time rather than
# downloaded on first request, which is the difference between a demo that
# answers in seconds and one that appears to hang.
#
# Needs about 700 MB of memory. Measured 554 MB with both models and the app
# loaded, and torch is most of it. Anything capped at 512 MB will not run this.
#
# For local development against your own syllabi, use Dockerfile.local.

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# Spaces runs as uid 1000.
RUN useradd -m -u 1000 app

WORKDIR /app

COPY requirements.txt .

# Install the CPU build of torch first, explicitly.
#
# On Linux, plain `pip install torch` resolves to the CUDA build and drags in
# several gigabytes of NVIDIA runtime that a CPU container never executes. That
# was a single 3 GB layer, and the whole image was 3.4 GB, which is paid for on
# every cold start because the platform pulls the image before it can start.
#
# Installing it from the CPU index first means the later resolve sees torch
# already satisfied and leaves it alone.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y pytest pytest-asyncio pytest-cov coverage mypy ruff streamlit \
    && pip cache purge || true

COPY src/ ./src/
COPY evals/ ./evals/
COPY static/ ./static/
COPY data/eval/syllabi/ ./data/eval/syllabi/
# Pre-generated so a cold start does not spend five LLM calls re-extracting facts
# that never change.
COPY data/demo_summaries/ ./data/demo_summaries/

# Warm the model cache so the first visitor does not pay for the download.
ENV HF_HOME=/app/.cache/huggingface
RUN python -c "\
from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('all-MiniLM-L6-v2'); \
CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2'); \
print('models cached')"

# The vector store is built at startup and lives inside the container. It is
# deliberately disposable: this app scales to zero, and clients re-ingest from
# their own cached copy when they find their course missing.
ENV SYLLABUSAI_DATA_DIR=/app/data/runtime
RUN mkdir -p /app/data/runtime && chown -R app:app /app

USER app

# Both modes at once: DEMO_MODE serves the sample syllabi and the demo page for
# anyone who lands on the URL, HOSTED_MODE lets extension users index their own
# courses in their own namespace with a daily budget on top.
ENV DEMO_MODE=1 \
    HOSTED_MODE=1 \
    LLM_PROVIDER=openai_compat \
    RATE_LIMIT_ENABLED=true \
    PORT=7860

EXPOSE 7860

# Single worker on purpose: the metrics and conversation state are in process, and
# the free tier has one core anyway.
CMD ["sh", "-c", "uvicorn src.api:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
