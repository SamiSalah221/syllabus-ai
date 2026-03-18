import logging
from dataclasses import dataclass, field

import ollama

from src.config import LLM_MODEL, LLM_TEMPERATURE, OLLAMA_BASE_URL
from src.retrieval import RetrievedChunk, retrieve_context

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are SyllabusAI, a helpful course assistant. Answer the student's question \
based ONLY on the provided syllabus and assignment context.

Rules:
- Be concise and direct
- Cite specific dates, percentages, or policies when available
- If the answer is not in the context, say: "I don't see that in the syllabus. \
You may want to check with your professor."
- Never make up information that isn't in the context
- Format dates and deadlines clearly"""


@dataclass
class ChatMessage:
    role: str  # "user" or "assistant"
    content: str


@dataclass
class ChatResponse:
    answer: str
    sources: list[RetrievedChunk]
    model: str = LLM_MODEL


@dataclass
class ConversationState:
    course_id: int
    history: list[ChatMessage] = field(default_factory=list)
    max_history: int = 10

    def add_message(self, role: str, content: str):
        self.history.append(ChatMessage(role=role, content=content))
        # Keep only the last N messages
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history :]

    def get_messages(self) -> list[dict]:
        return [{"role": m.role, "content": m.content} for m in self.history]


def _format_context(chunks: list[RetrievedChunk]) -> str:
    parts = []
    for i, chunk in enumerate(chunks, 1):
        source_label = chunk.source_type.capitalize()
        parts.append(f"[Source {i} - {source_label}]\n{chunk.content}")
    return "\n\n".join(parts)


def generate_answer(
    question: str,
    course_id: int,
    conversation: ConversationState | None = None,
) -> ChatResponse:
    chunks = retrieve_context(question, course_id)

    if not chunks:
        return ChatResponse(
            answer="No syllabus data found for this course. Please ingest the syllabus first.",
            sources=[],
        )

    context = _format_context(chunks)

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    if conversation:
        messages.extend(conversation.get_messages())

    messages.append(
        {
            "role": "user",
            "content": f"Context from syllabus:\n{context}\n\nStudent Question: {question}",
        }
    )

    client = ollama.Client(host=OLLAMA_BASE_URL)
    response = client.chat(
        model=LLM_MODEL,
        messages=messages,
        options={"temperature": LLM_TEMPERATURE},
    )

    answer = response.message.content

    if conversation:
        conversation.add_message("user", question)
        conversation.add_message("assistant", answer)

    logger.info(f"Generated answer for '{question[:50]}...' using {len(chunks)} sources")

    return ChatResponse(answer=answer, sources=chunks)
