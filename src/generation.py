import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from src.budget import CHARS_PER_TOKEN
from src.citations import strip_citations, strip_stream
from src.config import LLM_TEMPERATURE, MULTI_PROMPT_TOKENS, active_model_name
from src.llm import LLMProvider, get_provider
from src.retrieval import CourseScope, RetrievedChunk, retrieve_across, retrieve_context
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
- Format dates and deadlines clearly
- Do not write citation marks, source numbers or bracketed references"""

MULTI_COURSE_PROMPT = SYSTEM_PROMPT + """
- The context comes from several of the student's courses, and each passage is \
labelled with its course. Name the course for every fact you state
- When the question is about all the courses, say which of the listed courses do \
not mention it in the passages provided
- Never carry a fact from one course over to another"""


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
    # None for a conversation that spans several courses.
    course_id: int | None
    history: list[ChatMessage] = field(default_factory=list)
    max_history: int = 10

    def add_message(self, role: str, content: str):
        self.history.append(ChatMessage(role=role, content=content))
        # Keep only the last N messages
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history :]

    def get_messages(self) -> list[dict]:
        return [{"role": m.role, "content": m.content} for m in self.history]


def _course_label(course_id: int, course_name: str) -> str:
    # A name is text off a web page, and one with a newline or a bracket in it
    # would break out of the label it sits in.
    name = " ".join(course_name.replace("[", "(").replace("]", ")").split())
    return name[:200] or f"Course {course_id}"


def _format_context(chunks: list[RetrievedChunk], by_course: bool = False) -> str:
    parts = []
    for i, chunk in enumerate(chunks, 1):
        source_label = chunk.source_type.capitalize()
        if by_course:
            course = _course_label(
                chunk.metadata["course_id"], chunk.metadata["course_name"]
            )
            source_label = f"{course} ({source_label})"
        parts.append(f"[Source {i} - {source_label}]\n{chunk.content}")
    return "\n\n".join(parts)


NO_DATA_ANSWER = (
    "No syllabus data found for this course. Please ingest the syllabus first."
)


# How much of a multi course prompt earlier turns may take.
MULTI_HISTORY_CHARS = 1500


def _recent_history(messages: list[dict], budget: int) -> list[dict]:
    """The latest whole exchanges that fit."""
    kept: list[dict] = []
    for end in range(len(messages), 1, -2):
        exchange = messages[end - 2 : end]
        budget -= sum(len(m["content"]) for m in exchange)
        if budget < 0:
            break
        kept = exchange + kept
    return kept


def _trim(text: str, question: str, limit: int) -> str:
    """Cut a passage to size, keeping the lines that share words with the question.

    Cutting from the end would drop whatever sits low in a passage, and the model
    would then report that the course does not mention it.
    """
    if len(text) <= limit:
        return text

    wanted = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2}
    pieces = [p for p in re.split(r"\n+|(?<=[.!?]) +", text) if p.strip()]
    ranked = sorted(
        range(len(pieces)),
        key=lambda i: -len(wanted & set(re.findall(r"[a-z0-9]+", pieces[i].lower()))),
    )

    keep: dict[int, str] = {}
    room = limit
    for index in ranked:
        if room <= 0:
            break
        keep[index] = pieces[index][:room]
        room -= len(keep[index]) + 1

    return "\n".join(keep[index] for index in sorted(keep))


def _fit(
    question: str, chunks: list[RetrievedChunk], room: int
) -> list[RetrievedChunk]:
    """Trim passages to share the room. Short ones leave theirs to the longer."""
    limits: dict[int, int] = {}
    order = sorted(range(len(chunks)), key=lambda i: len(chunks[i].content))
    for position, index in enumerate(order):
        share = max(0, room) // (len(order) - position)
        limits[index] = min(len(chunks[index].content), share)
        room -= limits[index]

    return [
        replace(chunk, content=_trim(chunk.content, question, limits[i]))
        for i, chunk in enumerate(chunks)
    ]


def _build_messages(
    question: str,
    chunks: list[RetrievedChunk],
    conversation: ConversationState | None,
    courses: list[CourseScope] | None = None,
) -> list[dict]:
    system = MULTI_COURSE_PROMPT if courses else SYSTEM_PROMPT
    messages = [{"role": "system", "content": system}]

    history = conversation.get_messages() if conversation else []
    if courses:
        history = _recent_history(history, MULTI_HISTORY_CHARS)
    messages.extend(history)

    if courses:
        names = "\n".join(
            f"- {_course_label(c.course_id, c.course_name)}" for c in courses
        )
        opening = f"Courses being asked about:\n{names}\n\nContext from syllabi:"
        # Everything that is not passage text: the instructions, the history, the
        # question, and each passage's label.
        fixed = (
            len(system)
            + len(opening)
            + len(question)
            + sum(len(m["content"]) for m in history)
            + len(_format_context([replace(c, content="") for c in chunks], True))
            + 40
        )
        chunks = _fit(question, chunks, MULTI_PROMPT_TOKENS * CHARS_PER_TOKEN - fixed)
    else:
        opening = "Context from syllabus:"
    context = _format_context(chunks, by_course=bool(courses))

    messages.append(
        {
            "role": "user",
            "content": f"{opening}\n{context}\n\nStudent Question: {question}",
        }
    )
    return messages


def _record_exchange(
    conversation: ConversationState | None, question: str, answer: str
) -> None:
    if conversation:
        conversation.add_message("user", question)
        conversation.add_message("assistant", answer)


def _complete(
    question: str,
    chunks: list[RetrievedChunk],
    conversation: ConversationState | None,
    provider: LLMProvider | None,
    courses: list[CourseScope] | None = None,
) -> ChatResponse:
    if not chunks:
        return ChatResponse(answer=NO_DATA_ANSWER, sources=[])

    messages = _build_messages(question, chunks, conversation, courses)
    raw = (provider or get_provider()).chat(messages, temperature=LLM_TEMPERATURE)
    answer = strip_citations(raw)

    _record_exchange(conversation, question, answer)

    logger.info(f"Generated an answer using {len(chunks)} sources")

    return ChatResponse(answer=answer, sources=chunks)


def _stream_completion(
    question: str,
    chunks: list[RetrievedChunk],
    conversation: ConversationState | None,
    provider: LLMProvider | None,
    courses: list[CourseScope] | None = None,
) -> tuple[list[RetrievedChunk], Iterator[str]]:
    if not chunks:
        def _no_data() -> Iterator[str]:
            yield NO_DATA_ANSWER

        return [], _no_data()

    messages = _build_messages(question, chunks, conversation, courses)

    def _stream() -> Iterator[str]:
        pieces: list[str] = []
        active = provider or get_provider()
        for piece in strip_stream(active.stream(messages, temperature=LLM_TEMPERATURE)):
            pieces.append(piece)
            yield piece

        _record_exchange(conversation, question, "".join(pieces))
        logger.info(f"Streamed an answer using {len(chunks)} sources")

    return chunks, _stream()


def generate_answer(
    question: str,
    course_id: int,
    conversation: ConversationState | None = None,
    tenant: str = DEFAULT_TENANT,
    provider: LLMProvider | None = None,
) -> ChatResponse:
    chunks = retrieve_context(question, course_id, tenant=tenant)
    return _complete(question, chunks, conversation, provider)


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
    return _stream_completion(question, chunks, conversation, provider)


def generate_answer_across(
    question: str,
    courses: list[CourseScope],
    conversation: ConversationState | None = None,
    provider: LLMProvider | None = None,
) -> ChatResponse:
    chunks = retrieve_across(question, courses)
    return _complete(question, chunks, conversation, provider, courses)


def generate_answer_stream_across(
    question: str,
    courses: list[CourseScope],
    conversation: ConversationState | None = None,
    provider: LLMProvider | None = None,
) -> tuple[list[RetrievedChunk], Iterator[str]]:
    chunks = retrieve_across(question, courses)
    return _stream_completion(question, chunks, conversation, provider, courses)
