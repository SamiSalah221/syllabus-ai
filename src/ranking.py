"""Reranking.

Dense retrieval compares two independently produced embeddings, so it can only
know that a question and a chunk landed near each other in vector space. A cross
encoder reads the question and the chunk together and scores that pair directly,
which is slower but much better at ordering.

BM25 keyword search fused with the dense ranking was implemented and measured
here first. On its own it was a real gain, pooled hit@1 0.631 to 0.769, but once
the cross encoder was added it contributed nothing: dense plus rerank and hybrid
plus rerank scored identically on every metric in both conditions. It was removed
rather than kept as unearned complexity. See README for the full table.
"""

import logging
from functools import lru_cache

from langchain_core.documents import Document

from src.config import RERANK_MODEL

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_reranker():
    """Load the cross encoder once per process."""
    from sentence_transformers import CrossEncoder

    logger.info(f"Loading reranker: {RERANK_MODEL}")
    return CrossEncoder(RERANK_MODEL)


def rerank(question: str, documents: list[Document], k: int) -> list[tuple[Document, float]]:
    """Score each chunk against the question directly and take the best k.

    Scores are passed through a sigmoid so they read as a 0 to 1 relevance, which
    is what the Streamlit UI and the extension display.
    """
    if not documents:
        return []

    import numpy as np

    model = get_reranker()
    logits = model.predict([(question, d.page_content) for d in documents])
    probabilities = 1.0 / (1.0 + np.exp(-np.asarray(logits, dtype=float)))

    ranked = sorted(zip(documents, probabilities), key=lambda pair: pair[1], reverse=True)
    return [(document, float(score)) for document, score in ranked[:k]]
