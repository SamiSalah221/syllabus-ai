import logging
from collections.abc import Iterator
from dataclasses import dataclass, field

from src.config import LLM_TEMPERATURE, active_model_name
from src.llm import LLMProvider, get_provider
from src.retrieval import RetrievedChunk, retrieve_context
from src.tenancy import DEFAULT_TENANT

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
    model: str = field(default_factory=active_model_name)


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


NO_DATA_ANSWER = (
    "No syllabus data found for this course. Please ingest the syllabus first."
)


def _build_messages(
    question: str,
    chunks: list[RetrievedChunk],
    conversation: ConversationState | None,
) -> list[dict]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    if conversation:
        messages.extend(conversation.get_messages())

    messages.append(
        {
            "role": "user",
            "content": (
                f"Context from syllabus:\n{_format_context(chunks)}\n\n"
                f"Student Question: {question}"
            ),
        }
    )
    return messages


def _record_exchange(
    conversation: ConversationState | None, question: str, answer: str
) -> None:
    if conversation:
        conversation.add_message("user", question)
        conversation.add_message("assistant", answer)


def generate_answer(
    question: str,
    course_id: int,
    conversation: ConversationState | None = None,
    tenant: str = DEFAULT_TENANT,
    provider: LLMProvider | None = None,
) -> ChatResponse:
    chunks = retrieve_context(question, course_id, tenant=tenant)

    if not chunks:
        return ChatResponse(answer=NO_DATA_ANSWER, sources=[])

    messages = _build_messages(question, chunks, conversation)
    answer = (provider or get_provider()).chat(messages, temperature=LLM_TEMPERATURE)

    _record_exchange(conversation, question, answer)

    logger.info(f"Generated answer for '{question[:50]}...' using {len(chunks)} sources")

    return ChatResponse(answer=answer, sources=chunks)


def generate_answer_stream(
    question: str,
    course_id: int,
    conversation: ConversationState | None = None,
    tenant: str = DEFAULT_TENANT,
    provider: LLMProvider | None = None,
) -> tuple[list[RetrievedChunk], Iterator[str]]:
    """Retrieve once, then stream the answer.

    Returns the sources immediately alongside a generator of answer fragments, so
    a caller can show citations before generation finishes. Conversation history
    is recorded once the stream is fully consumed.
    """
    chunks = retrieve_context(question, course_id, tenant=tenant)

    if not chunks:
        def _no_data() -> Iterator[str]:
            yield NO_DATA_ANSWER

        return [], _no_data()

    messages = _build_messages(question, chunks, conversation)

    def _stream() -> Iterator[str]:
        pieces: list[str] = []
        active = provider or get_provider()
        for piece in active.stream(messages, temperature=LLM_TEMPERATURE):
            pieces.append(piece)
            yield piece

        _record_exchange(conversation, question, "".join(pieces))
        logger.info(
            f"Streamed answer for '{question[:50]}...' using {len(chunks)} sources"
        )

    return chunks, _stream()
