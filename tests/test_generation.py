from unittest.mock import MagicMock, patch

from src.generation import (
    NO_DATA_ANSWER,
    ConversationState,
    generate_answer,
    generate_answer_stream,
)
from src.retrieval import RetrievedChunk


def _chunk(content: str, source_type: str = "syllabus", score: float = 0.9) -> RetrievedChunk:
    return RetrievedChunk(
        content=content,
        source_type=source_type,
        score=score,
        metadata={"source_type": source_type},
    )


def _provider(answer: str = "", pieces: list[str] | None = None) -> MagicMock:
    provider = MagicMock()
    provider.chat.return_value = answer
    provider.stream.return_value = iter(pieces or [])
    return provider


def test_conversation_state_trims_to_max_history():
    conversation = ConversationState(course_id=1, max_history=4)

    for i in range(6):
        conversation.add_message("user", f"question {i}")

    assert len(conversation.history) == 4
    # The oldest messages are dropped, the newest are kept.
    assert conversation.history[0].content == "question 2"
    assert conversation.history[-1].content == "question 5"


def test_conversation_state_get_messages_shape():
    conversation = ConversationState(course_id=1)
    conversation.add_message("user", "hi")
    conversation.add_message("assistant", "hello")

    assert conversation.get_messages() == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_includes_context_in_prompt(mock_retrieve, mock_get_provider):
    mock_retrieve.return_value = [_chunk("Midterm exam: March 15, 2026")]
    provider = _provider(answer="The midterm is on March 15, 2026.")
    mock_get_provider.return_value = provider

    result = generate_answer("When is the midterm?", course_id=1)

    assert result.answer == "The midterm is on March 15, 2026."
    assert len(result.sources) == 1

    messages = provider.chat.call_args.args[0]
    assert messages[0]["role"] == "system"
    # The retrieved context and the question both reach the model.
    assert "Midterm exam: March 15, 2026" in messages[-1]["content"]
    assert "When is the midterm?" in messages[-1]["content"]


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_sends_and_records_history(mock_retrieve, mock_get_provider):
    mock_retrieve.return_value = [_chunk("Late work loses 10 percent per day.")]
    provider = _provider(answer="You lose 10 percent per day.")
    mock_get_provider.return_value = provider

    conversation = ConversationState(course_id=1)
    conversation.add_message("user", "What about homework?")
    conversation.add_message("assistant", "There are five assignments.")

    generate_answer("And if it is late?", course_id=1, conversation=conversation)

    contents = [m["content"] for m in provider.chat.call_args.args[0]]
    assert "What about homework?" in contents
    assert "There are five assignments." in contents

    # The new exchange is appended for the next turn.
    assert conversation.history[-2].role == "user"
    assert conversation.history[-2].content == "And if it is late?"
    assert conversation.history[-1].role == "assistant"
    assert conversation.history[-1].content == "You lose 10 percent per day."


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_no_chunks_skips_llm(mock_retrieve, mock_get_provider):
    mock_retrieve.return_value = []

    result = generate_answer("When is the midterm?", course_id=42)

    assert result.sources == []
    assert result.answer == NO_DATA_ANSWER
    mock_get_provider.assert_not_called()


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_labels_each_source(mock_retrieve, mock_get_provider):
    mock_retrieve.return_value = [
        _chunk("Syllabus body text", source_type="syllabus"),
        _chunk("Assignment: Homework 1", source_type="assignment"),
    ]
    provider = _provider(answer="answer")
    mock_get_provider.return_value = provider

    generate_answer("question", course_id=1)

    prompt = provider.chat.call_args.args[0][-1]["content"]
    assert "[Source 1 - Syllabus]" in prompt
    assert "[Source 2 - Assignment]" in prompt


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_stream_yields_pieces_and_returns_sources(
    mock_retrieve, mock_get_provider
):
    mock_retrieve.return_value = [_chunk("Final exam: May 4, 2026")]
    mock_get_provider.return_value = _provider(pieces=["The final ", "is May 4."])

    sources, stream = generate_answer_stream("When is the final?", course_id=1)

    # Sources are available before the answer is consumed.
    assert len(sources) == 1
    assert sources[0].content == "Final exam: May 4, 2026"
    # A trailing space waits for the next token, in case a citation mark
    # follows it, so only the joined text is exact.
    assert "".join(stream) == "The final is May 4."


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_stream_records_history_after_consumption(
    mock_retrieve, mock_get_provider
):
    mock_retrieve.return_value = [_chunk("Final exam: May 4, 2026")]
    mock_get_provider.return_value = _provider(pieces=["The final ", "is May 4."])

    conversation = ConversationState(course_id=1)
    _, stream = generate_answer_stream(
        "When is the final?", course_id=1, conversation=conversation
    )

    # Nothing is recorded until the caller actually reads the stream.
    assert conversation.history == []

    list(stream)

    assert conversation.history[-2].content == "When is the final?"
    assert conversation.history[-1].content == "The final is May 4."


@patch("src.generation.get_provider")
@patch("src.generation.retrieve_context")
def test_generate_answer_stream_no_chunks(mock_retrieve, mock_get_provider):
    mock_retrieve.return_value = []

    sources, stream = generate_answer_stream("anything", course_id=42)

    assert sources == []
    assert list(stream) == [NO_DATA_ANSWER]
    mock_get_provider.assert_not_called()
