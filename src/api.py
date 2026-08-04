import json
import logging
from collections import OrderedDict
from collections.abc import Iterator

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from src.calendar_export import to_ics
from src.canvas_client import get_user_courses
from src.extraction import load_summary
from src.generation import ConversationState, generate_answer, generate_answer_stream
from src.ingestion import ingest_course, ingest_from_text
from src.pdf import PdfTooLarge, PdfUnreadable, extract_text
from src.retrieval import RetrievedChunk, has_course_data

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="SyllabusAI",
    description="RAG-powered chatbot for Canvas LMS course syllabi",
    version="0.1.0",
)

# Wildcard origins and credentials are mutually exclusive per the CORS spec, and
# no caller sends cookies to this API, so credentials stay off.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory conversation states, keyed by "session_id:course_id" and capped so a
# long-running server cannot grow without bound.
MAX_CONVERSATIONS = 200
conversations: OrderedDict[str, ConversationState] = OrderedDict()


def _get_conversation(session_id: str, course_id: int) -> ConversationState:
    key = f"{session_id}:{course_id}"

    if key in conversations:
        conversations.move_to_end(key)
        return conversations[key]

    conversation = ConversationState(course_id=course_id)
    conversations[key] = conversation

    while len(conversations) > MAX_CONVERSATIONS:
        evicted_key, _ = conversations.popitem(last=False)
        logger.info(f"Evicted conversation {evicted_key} (cap {MAX_CONVERSATIONS})")

    return conversation


class ChatRequest(BaseModel):
    question: str
    course_id: int
    session_id: str = "default"


class ChatResponse(BaseModel):
    answer: str
    sources: list[dict]


class IngestTextRequest(BaseModel):
    course_id: int
    course_name: str
    syllabus_text: str


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/courses")
def list_courses():
    try:
        courses = get_user_courses()
        return [
            {"id": c.id, "name": c.name, "code": c.code}
            for c in courses
        ]
    except ValueError as e:
        # Configuration errors are safe to surface: they tell the user what to set.
        raise HTTPException(status_code=503, detail=str(e))
    except Exception:
        logger.exception("Failed to fetch courses")
        raise HTTPException(status_code=500, detail="Failed to fetch courses from Canvas")


@app.post("/ingest/text")
def ingest_text(request: IngestTextRequest):
    try:
        num_chunks = ingest_from_text(
            request.course_id, request.course_name, request.syllabus_text
        )
        return {"status": "success", "chunks_created": num_chunks}
    except Exception:
        logger.exception("Text ingestion failed")
        raise HTTPException(status_code=500, detail="Ingestion failed")


@app.post("/ingest/pdf")
async def ingest_pdf(
    course_id: int = Form(...),
    course_name: str = Form(...),
    file: UploadFile = File(...),
):
    """Ingest a syllabus from an uploaded PDF.

    Declared before /ingest/{course_id}. FastAPI matches routes in declaration
    order, so the parameterized route would otherwise swallow this one and try to
    read "pdf" as a course id.
    """
    data = await file.read()

    try:
        text = extract_text(data)
    except (PdfTooLarge, PdfUnreadable) as e:
        # These messages describe the user's own file, so they are safe to return.
        raise HTTPException(status_code=400, detail=str(e))

    try:
        num_chunks = ingest_from_text(course_id, course_name, text)
    except Exception:
        logger.exception(f"PDF ingestion failed for course {course_id}")
        raise HTTPException(status_code=500, detail="Ingestion failed")

    return {
        "status": "success",
        "chunks_created": num_chunks,
        "characters_extracted": len(text),
    }


@app.post("/ingest/{course_id}")
def ingest(course_id: int):
    try:
        num_chunks = ingest_course(course_id)
        if num_chunks == 0:
            raise HTTPException(
                status_code=404,
                detail="No syllabus content found for this course",
            )
        return {"status": "success", "chunks_created": num_chunks}
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Ingestion failed for course {course_id}")
        raise HTTPException(status_code=500, detail="Ingestion failed")


def _serialize_sources(sources: list[RetrievedChunk]) -> list[dict]:
    return [
        {
            "content": s.content[:200],
            "source_type": s.source_type,
            "score": round(s.score, 3),
        }
        for s in sources
    ]


def _require_course_data(course_id: int) -> None:
    if not has_course_data(course_id):
        raise HTTPException(
            status_code=404,
            detail="No syllabus data found. Please ingest the course syllabus first.",
        )


@app.get("/courses/{course_id}/summary")
def course_summary(course_id: int):
    """Structured facts extracted from a syllabus at ingestion time."""
    summary = load_summary(course_id)
    if summary is None:
        raise HTTPException(
            status_code=404,
            detail="No summary for this course. Ingest the syllabus first.",
        )
    return summary


@app.get("/courses/{course_id}/deadlines.ics")
def course_deadlines(course_id: int):
    """Every extracted date as a calendar file."""
    summary = load_summary(course_id)
    if summary is None:
        raise HTTPException(
            status_code=404,
            detail="No summary for this course. Ingest the syllabus first.",
        )
    if not summary.key_dates:
        raise HTTPException(
            status_code=404, detail="No dates were found in this syllabus."
        )

    filename = f"course_{course_id}_deadlines.ics"
    return Response(
        content=to_ics(summary),
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    _require_course_data(request.course_id)

    conversation = _get_conversation(request.session_id, request.course_id)

    try:
        result = generate_answer(
            question=request.question,
            course_id=request.course_id,
            conversation=conversation,
        )
        return ChatResponse(
            answer=result.answer,
            sources=_serialize_sources(result.sources),
        )
    except Exception:
        logger.exception("Chat failed")
        raise HTTPException(status_code=500, detail="Failed to generate answer")


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@app.post("/chat/stream")
def chat_stream(request: ChatRequest):
    """Server-sent events: sources first, then answer tokens, then [DONE].

    Retrieval runs before the response starts so a failure there still surfaces as
    a normal HTTP error. Once tokens are flowing the status is already sent, so a
    mid-stream failure is reported as an error event instead.
    """
    _require_course_data(request.course_id)

    conversation = _get_conversation(request.session_id, request.course_id)

    try:
        sources, token_stream = generate_answer_stream(
            question=request.question,
            course_id=request.course_id,
            conversation=conversation,
        )
    except Exception:
        logger.exception("Chat stream failed to start")
        raise HTTPException(status_code=500, detail="Failed to generate answer")

    def event_stream() -> Iterator[str]:
        yield _sse({"type": "sources", "sources": _serialize_sources(sources)})
        try:
            for piece in token_stream:
                yield _sse({"type": "token", "content": piece})
        except Exception:
            logger.exception("Chat stream failed mid-generation")
            yield _sse({"type": "error", "message": "Failed to generate answer"})
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn

    from src.config import API_HOST, API_PORT

    uvicorn.run(app, host=API_HOST, port=API_PORT)
