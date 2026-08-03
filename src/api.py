import logging
from collections import OrderedDict

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.canvas_client import get_user_courses
from src.generation import ConversationState, generate_answer
from src.ingestion import ingest_course, ingest_from_text
from src.retrieval import has_course_data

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


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    if not has_course_data(request.course_id):
        raise HTTPException(
            status_code=404,
            detail="No syllabus data found. Please ingest the course syllabus first.",
        )

    conversation = _get_conversation(request.session_id, request.course_id)

    try:
        result = generate_answer(
            question=request.question,
            course_id=request.course_id,
            conversation=conversation,
        )
        return ChatResponse(
            answer=result.answer,
            sources=[
                {
                    "content": s.content[:200],
                    "source_type": s.source_type,
                    "score": round(s.score, 3),
                }
                for s in result.sources
            ],
        )
    except Exception:
        logger.exception("Chat failed")
        raise HTTPException(status_code=500, detail="Failed to generate answer")


if __name__ == "__main__":
    import uvicorn

    from src.config import API_HOST, API_PORT

    uvicorn.run(app, host=API_HOST, port=API_PORT)
