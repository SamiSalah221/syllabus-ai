import json
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from src.budget import budget, estimate_chat_cost, estimate_tokens
from src.calendar_export import to_ics
from src.canvas_client import get_user_courses
from src.config import (
    CHAT_RATE_LIMIT,
    DEMO_MODE,
    HOSTED_MODE,
    INGEST_RATE_LIMIT,
    MAX_QUESTION_CHARS,
    MAX_SYLLABUS_CHARS,
    RATE_LIMIT_ENABLED,
)
from src.documents import DocumentTooLarge, DocumentUnreadable, extract_any
from src.extraction import CourseSummary, load_summary
from src.generation import ConversationState, generate_answer, generate_answer_stream
from src.ingestion import ingest_course, ingest_from_text
from src.llm import LLMProvider, build_provider_with_key, check_configured_model
from src.observability import metrics
from src.readiness import readiness
from src.retrieval import RetrievedChunk, has_course_data
from src.tenancy import (
    TenantContext,
    TenantWriteDenied,
    is_demo_course,
    read_tenant,
    resolve_tenant,
    write_tenant,
)
from src.tenancy import registry as tenant_registry

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent.parent / "static"

def preload_demo_courses() -> None:
    """Index the bundled syllabi so a demo deployment has something to answer."""
    if not DEMO_MODE:
        return

    from src.demo import preload

    try:
        count = preload()
        logger.info(f"Demo mode ready, {count} courses ingested this start")
    except Exception:
        # A failed preload should be visible in the log, not a crash loop.
        logger.exception("Demo preload failed")

# In-memory conversation states, keyed by "session_id:course_id" and capped so a
# long-running server cannot grow without bound.
MAX_CONVERSATIONS = 200
conversations: OrderedDict[str, ConversationState] = OrderedDict()


@asynccontextmanager
async def lifespan(app: FastAPI):
    preload_demo_courses()
    # Says loudly at boot when the configured model is not one the provider
    # serves. The deployment ran for five days on a retired model without a
    # single line in the log that named the cause.
    try:
        check_configured_model()
    except Exception:
        logger.exception("Could not check the configured model")
    yield


app = FastAPI(
    title="SyllabusAI",
    description="RAG-powered chatbot for Canvas LMS course syllabi",
    version="0.1.0",
    lifespan=lifespan,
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

# Keyed by client address. Limits apply only when RATE_LIMIT_ENABLED, so local
# development is never throttled while the hosted demo can protect its API key.
limiter = Limiter(key_func=get_remote_address, enabled=RATE_LIMIT_ENABLED)
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Give it a minute and try again."},
    )


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    """Time every request, tag it with an id, and record it for /metrics."""
    request_id = uuid.uuid4().hex[:8]
    started = time.perf_counter()

    try:
        response = await call_next(request)
        status = response.status_code
    except Exception:
        elapsed = (time.perf_counter() - started) * 1000
        metrics.record(request.url.path, 500, elapsed)
        logger.exception(
            f"request_id={request_id} {request.method} {request.url.path} "
            f"status=500 duration_ms={elapsed:.1f}"
        )
        raise

    elapsed = (time.perf_counter() - started) * 1000
    metrics.record(request.url.path, status, elapsed)
    response.headers["X-Request-ID"] = request_id

    # Health checks are frequent and uninteresting, so they stay out of the log.
    if request.url.path != "/health":
        logger.info(
            f"request_id={request_id} {request.method} {request.url.path} "
            f"status={status} duration_ms={elapsed:.1f}"
        )

    return response


@app.get("/metrics")
def read_metrics():
    """Counters and latency percentiles since the process started."""
    snapshot = metrics.snapshot()
    snapshot["mode"] = {"demo": DEMO_MODE, "hosted": HOSTED_MODE}
    if HOSTED_MODE:
        snapshot["budget"] = budget.snapshot()
        snapshot["tenants"] = {
            "live_collections": tenant_registry.size(),
            "distinct": tenant_registry.tenants(),
        }
    return snapshot


def tenant_context(
    x_install_id: str | None = Header(default=None),
    x_canvas_host: str | None = Header(default=None),
) -> TenantContext:
    """The namespace this request reads and writes in.

    Outside hosted mode this is always the single shared namespace, so local
    development and the evaluation harness never have to send a header.
    """
    return resolve_tenant(x_install_id, x_canvas_host)


def _writable_tenant(context: TenantContext, course_id: int) -> str:
    """Resolve where to write, turning a refusal into the right HTTP status.

    Outside hosted mode a deployment with DEMO_MODE on is read only, which is
    what the public demo was before any of this existed. In hosted mode the
    write paths are open, and the tenancy rules decide who may write where.
    """
    if DEMO_MODE and not HOSTED_MODE:
        raise HTTPException(
            status_code=403,
            detail=(
                "This is a read only demo. Pick one of the sample courses, or run "
                "SyllabusAI locally to use your own syllabus."
            ),
        )

    try:
        return write_tenant(context, course_id)
    except TenantWriteDenied as e:
        raise HTTPException(status_code=403, detail=str(e))


def reading_tenant(context: TenantContext, course_id: int) -> str:
    """Where to read a course from, preferring the caller's own copy.

    Only differs from the plain rule inside the demo id band, where a student
    whose real course happens to share an id with a bundled sample should see
    their own syllabus rather than a stranger's.
    """
    if context.is_default or not is_demo_course(course_id):
        return read_tenant(context, course_id)

    return read_tenant(context, course_id, has_course_data(course_id, context.key))


def caller_key(request: Request, context: TenantContext) -> str:
    """What the daily quota counts against.

    The install id when there is one, and the client address otherwise, so a
    request with no install id cannot dodge the count by simply omitting it.
    """
    return context.install_id or f"ip:{get_remote_address(request)}"


def byo_provider(x_llm_key: str | None = Header(default=None)) -> LLMProvider | None:
    """A provider built from a key the caller brought, if they brought one.

    Nobody has to. It exists so a student who runs out of the shared daily
    budget has a way to keep working the same day. The key is used for this one
    request and then dropped: never stored, never written to a log.
    """
    if not x_llm_key or not HOSTED_MODE:
        return None
    try:
        return build_provider_with_key(x_llm_key.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="That API key is not usable.")


def _charge_or_refuse(caller: str, question: str, own_key: bool) -> int:
    """Spend from the daily budget, or explain when it will be back.

    Returns what was charged, so a generation that never reaches the provider
    can hand it back.
    """
    if not HOSTED_MODE or own_key:
        return 0

    estimate = estimate_chat_cost(question)
    denial = budget.check_chat(caller, estimate)
    if denial is not None:
        raise HTTPException(status_code=429, detail=denial.as_response())
    return estimate


def _extraction_allowed_for(
    caller: str, course_id: int, text: str, summary: "CourseSummary | None"
) -> tuple[bool, str]:
    """Whether to spend a model call, for callers that are not a text ingest.

    The file path used to skip this entirely: it neither checked the extraction
    budget nor told the client what happened, so a course read from a PDF could
    never say why its facts were missing.
    """
    if summary is not None:
        return False, "reused"

    if not HOSTED_MODE:
        return True, "extracted"

    denial = budget.check_extraction(caller, estimate_tokens(text))
    if denial is not None:
        logger.info(f"Extraction deferred for course {course_id}: {denial.code}")
        return False, f"deferred_{denial.code}"

    return True, "extracted"


def _extraction_allowed(caller: str, body: "IngestTextRequest") -> tuple[bool, str]:
    """Whether to spend a model call pulling facts out of this syllabus.

    Indexing the text is free: it runs on local CPU, so a student out of budget
    can still ask questions. Only the dates and the grading table cost anything,
    which makes them the right thing to postpone rather than refuse the whole
    ingestion over.
    """
    if body.summary is not None:
        return False, "reused"

    if not HOSTED_MODE:
        return True, "extracted"

    denial = budget.check_extraction(caller, estimate_tokens(body.syllabus_text))
    if denial is not None:
        logger.info(f"Extraction deferred for course {body.course_id}: {denial.code}")
        # Which limit was hit changes what a client should say. Running out
        # personally is a different situation from the whole service running dry,
        # and telling someone to come back tomorrow when they have simply read a
        # lot of syllabi today is misleading.
        return False, f"deferred_{denial.code}"

    return True, "extracted"


def _get_conversation(tenant: str, session_id: str, course_id: int) -> ConversationState:
    key = f"{tenant}:{session_id}:{course_id}"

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
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    course_id: int
    session_id: str = Field(default="default", max_length=200)


class ChatResponse(BaseModel):
    answer: str
    sources: list[dict]


class IngestTextRequest(BaseModel):
    course_id: int
    course_name: str = Field(max_length=500)
    syllabus_text: str = Field(min_length=1, max_length=MAX_SYLLABUS_CHARS)

    # Facts this server already extracted once and the client kept. A hosted
    # deployment scales to zero and loses its vector store, so clients re-ingest
    # from their own copy; handing the summary back means that costs no LLM call.
    summary: CourseSummary | None = None

    # Assignment rows scraped from Canvas. Dates read straight off the page are
    # more reliable than dates a model found in prose.
    assignments: list[dict] = Field(default_factory=list, max_length=200)


@app.get("/health")
def health_check():
    """Is the container up. Deliberately cheap, and deliberately not enough.

    The extension wakes the server with this and the popup polls it, so it must
    stay free. It is not a liveness check for the model: see /ready.
    """
    return {"status": "healthy"}


@app.get("/ready")
def ready_check(response: Response):
    """Will a question actually be answered right now.

    503 when the provider will not generate, so a scheduled check or a load
    balancer can tell the difference between a container that is up and a
    deployment that works. The answer is cached, so calling this often is fine.
    """
    result = readiness()
    if result.get("status") == "degraded":
        response.status_code = 503
    return result


@app.get("/courses")
def list_courses():
    if DEMO_MODE:
        from src.demo import demo_courses

        return demo_courses()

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
@limiter.limit(INGEST_RATE_LIMIT)
def ingest_text(
    request: Request,
    body: IngestTextRequest,
    context: TenantContext = Depends(tenant_context),
):
    tenant = _writable_tenant(context, body.course_id)
    caller = caller_key(request, context)
    summarize, extraction = _extraction_allowed(caller, body)

    try:
        num_chunks = ingest_from_text(
            body.course_id,
            body.course_name,
            body.syllabus_text,
            summarize=summarize,
            tenant=tenant,
            assignments=body.assignments,
            summary=body.summary,
        )
    except Exception:
        logger.exception("Text ingestion failed")
        raise HTTPException(status_code=500, detail="Ingestion failed")

    stored = load_summary(body.course_id, tenant)
    if summarize and stored is None:
        # Decided before the call, so it said "extracted" even when nothing was.
        extraction = "failed"

    return {
        "status": "success",
        "chunks_created": num_chunks,
        "extraction": extraction,
        "summary": stored,
    }


@app.post("/ingest/files")
@app.post("/ingest/pdf")
@limiter.limit(INGEST_RATE_LIMIT)
async def ingest_pdf(
    request: Request,
    course_id: int = Form(...),
    course_name: str = Form(...),
    files: list[UploadFile] = File(...),
    extra_text: str = Form(default=""),
    assignments: str = Form(default=""),
    context: TenantContext = Depends(tenant_context),
):
    """Ingest a syllabus from one or more uploaded files.

    PDF and Word, decided by the bytes rather than the file name. A real course
    attaches its syllabus as a .docx, and while this only read PDFs that course
    was answered from the one paragraph on the page.

    Still answers on /ingest/pdf, because an extension that has not been updated
    yet is still asking for it.

    More than one because a course can attach a syllabus, a schedule, and a
    grading policy as separate files, and the answer a student wants is as
    likely to be in the second as the first.

    `extra_text` is whatever the page itself said. A syllabus page usually
    carries something the file does not, an announcement or a changed date, so
    the two are indexed together rather than the file replacing the page.

    Declared before /ingest/{course_id}. FastAPI matches routes in declaration
    order, so the parameterized route would otherwise swallow this one and try to
    read "pdf" as a course id.
    """
    tenant = _writable_tenant(context, course_id)

    parts = []
    failures = []

    for upload in files:
        data = await upload.read()
        try:
            parts.append(extract_any(data, upload.filename or ""))
        except (DocumentTooLarge, DocumentUnreadable) as e:
            # One unreadable attachment should not lose the others.
            failures.append(f"{upload.filename}: {e}")

    if extra_text.strip():
        parts.append(extra_text.strip())

    if not parts:
        # These messages describe the user's own files, so they are safe to return.
        raise HTTPException(
            status_code=400,
            detail="; ".join(failures) or "Nothing readable in that file.",
        )

    text = "\n\n".join(parts)

    # Dates scraped off the Canvas page, which beat anything a model reads out of
    # prose. The worker used to drop these for every file based course, so a PDF
    # syllabus lost every real due date it had.
    scraped: list[dict] = []
    if assignments.strip():
        try:
            parsed = json.loads(assignments)
            if isinstance(parsed, list):
                scraped = [row for row in parsed if isinstance(row, dict)][:200]
        except json.JSONDecodeError:
            logger.warning(f"Ignoring unparseable assignments for course {course_id}")

    summarize, extraction = _extraction_allowed_for(
        caller_key(request, context), course_id, text, None
    )

    try:
        num_chunks = ingest_from_text(
            course_id,
            course_name,
            text,
            summarize=summarize,
            tenant=tenant,
            assignments=scraped,
        )
    except Exception:
        logger.exception(f"File ingestion failed for course {course_id}")
        raise HTTPException(status_code=500, detail="Ingestion failed")

    stored = load_summary(course_id, tenant)
    if summarize and stored is None:
        # The syllabus was read; pulling the facts out of it is what failed. The
        # client used to be told to open the chat tab so the syllabus would get
        # read, which is advice about a thing that already happened.
        extraction = "failed"

    return {
        "status": "success",
        "chunks_created": num_chunks,
        "characters_extracted": len(text),
        "files_read": len(parts) - (1 if extra_text.strip() else 0),
        "files_failed": failures,
        "extraction": extraction,
        # Returned so a client can cache what came out of the file and rebuild
        # later without downloading and uploading the whole file again.
        "text": text,
        "summary": stored,
    }


@app.post("/ingest/{course_id}")
@limiter.limit(INGEST_RATE_LIMIT)
def ingest(request: Request, course_id: int):
    """Pull a syllabus straight from Canvas using the operator's API token.

    Stays closed on a hosted deployment. The token belongs to whoever deployed
    the server, so letting a stranger drive it would read that person's courses.
    Extension users send the page they are already looking at to /ingest/text
    instead, which needs no token at all.
    """
    if DEMO_MODE or HOSTED_MODE:
        raise HTTPException(
            status_code=403,
            detail=(
                "This server cannot reach your Canvas account. Use the extension, "
                "which reads the syllabus page you are already signed in to."
            ),
        )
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


# Returned with every 404 that a client can fix by re-ingesting. The hosted
# server holds nothing a client cannot rebuild, so this is a routine event after
# a scale to zero rather than an error worth showing anyone.
NO_COURSE_DATA = {
    "code": "no_course_data",
    "detail": "No syllabus data found. Please ingest the course syllabus first.",
}


def _require_course_data(course_id: int, tenant: str) -> None:
    if not has_course_data(course_id, tenant):
        raise HTTPException(status_code=404, detail=NO_COURSE_DATA)


@app.get("/courses/{course_id}/summary")
def course_summary(course_id: int, context: TenantContext = Depends(tenant_context)):
    """Structured facts extracted from a syllabus at ingestion time."""
    summary = load_summary(course_id, reading_tenant(context, course_id))
    if summary is None:
        raise HTTPException(status_code=404, detail=NO_COURSE_DATA)
    return summary


@app.get("/courses/{course_id}/deadlines.ics")
def course_deadlines(course_id: int, context: TenantContext = Depends(tenant_context)):
    """Every extracted date as a calendar file."""
    summary = load_summary(course_id, reading_tenant(context, course_id))
    if summary is None:
        raise HTTPException(status_code=404, detail=NO_COURSE_DATA)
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
@limiter.limit(CHAT_RATE_LIMIT)
def chat(
    request: Request,
    body: ChatRequest,
    context: TenantContext = Depends(tenant_context),
    provider: LLMProvider | None = Depends(byo_provider),
):
    tenant = reading_tenant(context, body.course_id)
    _require_course_data(body.course_id, tenant)
    charged = _charge_or_refuse(
        caller_key(request, context), body.question, provider is not None
    )

    conversation = _get_conversation(tenant, body.session_id, body.course_id)

    try:
        result = generate_answer(
            question=body.question,
            course_id=body.course_id,
            conversation=conversation,
            tenant=tenant,
            provider=provider,
        )
    except Exception:
        logger.exception("Chat failed")
        # Nothing was generated, so nothing was spent.
        budget.refund(charged)
        raise HTTPException(status_code=500, detail="Failed to generate answer")

    if HOSTED_MODE and provider is None:
        budget.charge(estimate_tokens(result.answer))

    return ChatResponse(
        answer=result.answer,
        sources=_serialize_sources(result.sources),
    )


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@app.post("/chat/stream")
@limiter.limit(CHAT_RATE_LIMIT)
def chat_stream(
    request: Request,
    body: ChatRequest,
    context: TenantContext = Depends(tenant_context),
    provider: LLMProvider | None = Depends(byo_provider),
):
    """Server-sent events: sources first, then answer tokens, then [DONE].

    Retrieval runs before the response starts so a failure there still surfaces as
    a normal HTTP error. Once tokens are flowing the status is already sent, so a
    mid-stream failure is reported as an error event instead.
    """
    tenant = reading_tenant(context, body.course_id)
    _require_course_data(body.course_id, tenant)
    charged = _charge_or_refuse(
        caller_key(request, context), body.question, provider is not None
    )

    conversation = _get_conversation(tenant, body.session_id, body.course_id)

    try:
        sources, token_stream = generate_answer_stream(
            question=body.question,
            course_id=body.course_id,
            conversation=conversation,
            tenant=tenant,
            provider=provider,
        )
    except Exception:
        logger.exception("Chat stream failed to start")
        # Retrieval runs before the body starts, so nothing was generated.
        budget.refund(charged)
        raise HTTPException(status_code=500, detail="Failed to generate answer")

    def event_stream() -> Iterator[str]:
        yield _sse({"type": "sources", "sources": _serialize_sources(sources)})
        answered = 0
        try:
            for piece in token_stream:
                answered += len(piece)
                yield _sse({"type": "token", "content": piece})
        except Exception:
            logger.exception("Chat stream failed mid-generation")
            # A stream that produced nothing before failing never reached the
            # provider either, most often because the model is gone.
            if not answered:
                budget.refund(charged)
            yield _sse({"type": "error", "message": "Failed to generate answer"})

        if HOSTED_MODE and provider is None and answered:
            budget.charge(estimate_tokens("x" * answered))
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/", include_in_schema=False)
def root():
    """The demo page, but only when this is actually a demo deployment.

    Serving it locally was actively confusing: it lists five sample courses that
    have nothing to do with the syllabi the user has ingested, so it looked like
    a second, broken interface. Locally this points at the things that are real.
    """
    index = STATIC_DIR / "index.html"
    if DEMO_MODE and index.exists():
        return FileResponse(index)

    return {
        "service": "SyllabusAI",
        "mode": "local",
        "hint": "This is the API. The interface is the Chrome extension.",
        "api_docs": "/docs",
        "health": "/health",
        "metrics": "/metrics",
    }


if __name__ == "__main__":
    import uvicorn

    from src.config import API_HOST, API_PORT

    uvicorn.run(app, host=API_HOST, port=API_PORT)
