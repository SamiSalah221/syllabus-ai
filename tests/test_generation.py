from unittest.mock import MagicMock, patch

from src.generation import ConversationState, generate_answer
from src.retrieval import RetrievedChunk


def _chunk(content: str, source_type: str = "syllabus", score: float = 0.9) -> RetrievedChunk:
    return RetrievedChunk(
        content=content,
        source_type=source_type,
        score=score,
        metadata={"source_type": source_type},
    )


def _mock_ollama_client(answer: str) -> MagicMock:
    client = MagicMock()
    client.chat.return_value.message.content = answer
    return client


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


@patch("src.generation.ollama.Client")
@patch("src.generation.retrieve_context")
def test_generate_answer_includes_context_in_prompt(mock_retrieve, mock_client_cls):
    mock_retrieve.return_value = [_chunk("Midterm exam: March 15, 2026")]
    mock_client_cls.return_value = _mock_ollama_client("The midterm is on March 15, 2026.")

    result = generate_answer("When is the midterm?", course_id=1)

    assert result.answer == "The midterm is on March 15, 2026."
    assert len(result.sources) == 1

    messages = mock_client_cls.return_value.chat.call_args.kwargs["messages"]
    assert messages[0]["role"] == "system"
    # The retrieved context and the question both reach the model.
    assert "Midterm exam: March 15, 2026" in messages[-1]["content"]
    assert "When is the midterm?" in messages[-1]["content"]


@patch("src.generation.ollama.Client")
@patch("src.generation.retrieve_context")
def test_generate_answer_sends_and_records_history(mock_retrieve, mock_client_cls):
    mock_retrieve.return_value = [_chunk("Late work loses 10 percent per day.")]
    mock_client_cls.return_value = _mock_ollama_client("You lose 10 percent per day.")

    conversation = ConversationState(course_id=1)
    conversation.add_message("user", "What about homework?")
    conversation.add_message("assistant", "There are five assignments.")

    generate_answer("And if it is late?", course_id=1, conversation=conversation)

    messages = mock_client_cls.return_value.chat.call_args.kwargs["messages"]
    history_contents = [m["content"] for m in messages]
    assert "What about homework?" in history_contents
    assert "There are five assignments." in history_contents

    # The new exchange is appended for the next turn.
    assert conversation.history[-2].role == "user"
    assert conversation.history[-2].content == "And if it is late?"
    assert conversation.history[-1].role == "assistant"
    assert conversation.history[-1].content == "You lose 10 percent per day."


@patch("src.generation.ollama.Client")
@patch("src.generation.retrieve_context")
def test_generate_answer_no_chunks_skips_llm(mock_retrieve, mock_client_cls):
    mock_retrieve.return_value = []

    result = generate_answer("When is the midterm?", course_id=42)

    assert result.sources == []
    assert "ingest" in result.answer.lower()
    mock_client_cls.assert_not_called()


@patch("src.generation.ollama.Client")
@patch("src.generation.retrieve_context")
def test_generate_answer_labels_each_source(mock_retrieve, mock_client_cls):
    mock_retrieve.return_value = [
        _chunk("Syllabus body text", source_type="syllabus"),
        _chunk("Assignment: Homework 1", source_type="assignment"),
    ]
    mock_client_cls.return_value = _mock_ollama_client("answer")

    generate_answer("question", course_id=1)

    prompt = mock_client_cls.return_value.chat.call_args.kwargs["messages"][-1]["content"]
    assert "[Source 1 - Syllabus]" in prompt
    assert "[Source 2 - Assignment]" in prompt
