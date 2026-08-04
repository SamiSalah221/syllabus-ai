import json
import sys
from pathlib import Path

import requests
import streamlit as st

# Streamlit runs this file directly, so the repo root is not on the path.
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.grades import ScoredComponent, summarize  # noqa: E402

API_URL = "http://localhost:8000"


def render_sources(sources):
    """Show the retrieved chunks behind an answer."""
    if not sources:
        return
    with st.expander("View sources"):
        for src in sources:
            st.markdown(
                f"**{src['source_type']}** (relevance: {src['score']})\n\n"
                f"```\n{src['content']}\n```"
            )


def stream_answer(question, course_id):
    """Stream an answer from the API.

    Returns a generator of text fragments for st.write_stream, plus a dict that
    fills in with the sources once the first event arrives. The sources are sent
    before any token, so they are populated by the time the stream is consumed.
    """
    received = {}

    def fragments():
        with requests.post(
            f"{API_URL}/chat/stream",
            json={
                "question": question,
                "course_id": course_id,
                "session_id": "streamlit",
            },
            stream=True,
            timeout=300,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line or not line.startswith("data: "):
                    continue
                payload = line[len("data: ") :]
                if payload == "[DONE]":
                    break
                event = json.loads(payload)
                if event["type"] == "sources":
                    received["sources"] = event["sources"]
                elif event["type"] == "token":
                    yield event["content"]
                elif event["type"] == "error":
                    yield f"\n\n_{event['message']}_"

    return fragments(), received


def fetch_summary(course_id):
    """Structured facts pulled out of the syllabus at ingestion time."""
    try:
        resp = requests.get(f"{API_URL}/courses/{course_id}/summary", timeout=30)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def render_course_facts(summary, course_id):
    """Key dates, the calendar download, and the grading breakdown."""
    key_dates = summary.get("key_dates") or []
    grading = summary.get("grading") or []

    if not key_dates and not grading:
        return

    with st.expander("Course facts", expanded=False):
        if key_dates:
            st.markdown("**Key dates**")
            st.dataframe(
                [
                    {
                        "Date": d["date"],
                        "What": d["title"],
                        "Type": (d.get("kind") or "other").capitalize(),
                    }
                    for d in sorted(key_dates, key=lambda d: d["date"])
                ],
                hide_index=True,
                use_container_width=True,
            )

            try:
                ics = requests.get(
                    f"{API_URL}/courses/{course_id}/deadlines.ics", timeout=30
                )
                if ics.ok:
                    st.download_button(
                        "Add these to your calendar",
                        data=ics.content,
                        file_name=f"course_{course_id}_deadlines.ics",
                        mime="text/calendar",
                    )
            except Exception:
                pass

        if grading:
            st.markdown("**Grading**")
            total = sum(c["weight_percent"] for c in grading)
            st.dataframe(
                [
                    {"Component": c["name"], "Weight": f"{c['weight_percent']:g} percent"}
                    for c in grading
                ],
                hide_index=True,
                use_container_width=True,
            )
            if abs(total - 100) > 0.5:
                # Worth saying out loud rather than quietly showing wrong math.
                st.caption(
                    f"These add up to {total:g} percent, so the syllabus may list "
                    "more components than were found."
                )

        for label, key in (
            ("Late work", "late_policy"),
            ("Office hours", "office_hours"),
            ("Contact", "contact"),
        ):
            if summary.get(key):
                st.markdown(f"**{label}:** {summary[key]}")


def render_grade_calculator(grading, course_id):
    """What do I need on what is left, which is the real week 14 question."""
    if not grading:
        return

    with st.expander("Grade calculator", expanded=False):
        st.caption(
            "Enter the scores you already have. Leave anything ungraded blank."
        )

        components = []
        for index, component in enumerate(grading):
            columns = st.columns([3, 2, 2])
            columns[0].markdown(f"**{component['name']}**")
            columns[1].markdown(f"{component['weight_percent']:g} percent")
            earned = columns[2].number_input(
                "Your score",
                min_value=0.0,
                max_value=150.0,
                value=None,
                step=1.0,
                key=f"grade_{course_id}_{index}",
                label_visibility="collapsed",
                placeholder="not graded",
            )
            components.append(
                ScoredComponent(
                    name=component["name"],
                    weight_percent=float(component["weight_percent"]),
                    earned_percent=earned,
                )
            )

        target = st.slider("Target grade", 50, 100, 90, key=f"target_{course_id}")
        result = summarize(components, float(target))

        columns = st.columns(3)
        columns[0].metric(
            "Current grade",
            f"{result['current_grade']:.1f}" if result["current_grade"] is not None else "n/a",
        )
        columns[1].metric("Points locked in", f"{result['points_locked_in']:.1f}")
        columns[2].metric("Still to play for", f"{result['remaining_weight']:.0f}")

        st.markdown(f"**{result['verdict']}**")


def answer_without_streaming(question, course_id):
    """Fallback for when the streaming endpoint is unavailable."""
    resp = requests.post(
        f"{API_URL}/chat",
        json={
            "question": question,
            "course_id": course_id,
            "session_id": "streamlit",
        },
        timeout=300,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["answer"], data.get("sources", [])

st.set_page_config(page_title="SyllabusAI", page_icon="📚", layout="centered")

st.title("📚 SyllabusAI")
st.caption("Ask questions about your course syllabus instead of reading the whole thing.")

# --- Sidebar: Course selection & ingestion ---
with st.sidebar:
    st.header("Course Setup")

    input_mode = st.radio(
        "Data source",
        ["Canvas LMS", "Upload or paste syllabus"],
        help="Pull from Canvas, upload a PDF, or paste the text.",
    )

    if input_mode == "Canvas LMS":
        if st.button("Load my courses"):
            try:
                resp = requests.get(f"{API_URL}/courses", timeout=10)
                resp.raise_for_status()
                st.session_state["courses"] = resp.json()
            except Exception as e:
                st.error(f"Could not load courses: {e}")

        courses = st.session_state.get("courses", [])
        if courses:
            selected = st.selectbox(
                "Select a course",
                courses,
                format_func=lambda c: f"{c['name']} ({c['code']})",
            )
            st.session_state["active_course_id"] = selected["id"]
            st.session_state["active_course_name"] = selected["name"]

            if st.button("Ingest syllabus"):
                with st.spinner("Pulling syllabus from Canvas..."):
                    try:
                        resp = requests.post(
                            f"{API_URL}/ingest/{selected['id']}", timeout=60
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        st.success(
                            f"Ingested {data['chunks_created']} chunks from "
                            f"{selected['name']}"
                        )
                        st.session_state["ingested"] = True
                    except Exception as e:
                        st.error(f"Ingestion failed: {e}")

    else:  # Upload or paste syllabus
        course_name = st.text_input("Course name", value="Demo Course")
        course_id = st.number_input("Course ID (any number)", value=99999, step=1)

        uploaded = st.file_uploader("Upload a syllabus PDF", type=["pdf"])

        if uploaded is not None and st.button("Ingest PDF"):
            with st.spinner("Reading the PDF..."):
                try:
                    resp = requests.post(
                        f"{API_URL}/ingest/pdf",
                        data={"course_id": int(course_id), "course_name": course_name},
                        files={
                            "file": (uploaded.name, uploaded.getvalue(), "application/pdf")
                        },
                        timeout=300,
                    )
                    if resp.status_code == 400:
                        st.error(resp.json().get("detail", "That PDF could not be read."))
                    else:
                        resp.raise_for_status()
                        data = resp.json()
                        st.success(
                            f"Ingested {data['chunks_created']} chunks from "
                            f"{data['characters_extracted']:,} characters"
                        )
                        st.session_state["active_course_id"] = course_id
                        st.session_state["active_course_name"] = course_name
                except Exception as e:
                    st.error(f"Ingestion failed: {e}")

        syllabus_text = st.text_area(
            "Or paste your syllabus text here",
            height=180,
            placeholder="Paste the full text of your course syllabus...",
        )

        if st.button("Ingest pasted syllabus") and syllabus_text:
            with st.spinner("Processing syllabus..."):
                try:
                    resp = requests.post(
                        f"{API_URL}/ingest/text",
                        json={
                            "course_id": course_id,
                            "course_name": course_name,
                            "syllabus_text": syllabus_text,
                        },
                        timeout=300,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    st.success(f"Ingested {data['chunks_created']} chunks")
                    st.session_state["active_course_id"] = course_id
                    st.session_state["active_course_name"] = course_name
                    st.session_state["ingested"] = True
                except Exception as e:
                    st.error(f"Ingestion failed: {e}")

    st.divider()
    st.caption("Built with LangChain, ChromaDB, and Ollama")

# --- Main: Chat interface ---
course_id = st.session_state.get("active_course_id")
course_name = st.session_state.get("active_course_name", "")

if course_name:
    st.markdown(f"**Chatting about:** {course_name}")

if course_id:
    summary = fetch_summary(course_id)
    if summary:
        render_course_facts(summary, course_id)
        render_grade_calculator(summary.get("grading") or [], course_id)

# Initialize chat history
if "messages" not in st.session_state:
    st.session_state["messages"] = []

# Display chat history
for msg in st.session_state["messages"]:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        render_sources(msg.get("sources"))

# Chat input
if prompt := st.chat_input("Ask about your syllabus..."):
    if not course_id:
        st.warning("Please select and ingest a course first (see sidebar).")
    else:
        # Show user message
        st.session_state["messages"].append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Get AI response, streamed so text appears as it is generated
        with st.chat_message("assistant"):
            try:
                try:
                    fragments, received = stream_answer(prompt, course_id)
                    answer = st.write_stream(fragments)
                    sources = received.get("sources", [])
                except requests.RequestException:
                    with st.spinner("Thinking..."):
                        answer, sources = answer_without_streaming(prompt, course_id)
                    st.markdown(answer)

                render_sources(sources)

                st.session_state["messages"].append(
                    {"role": "assistant", "content": answer, "sources": sources}
                )
            except Exception as e:
                st.error(f"Error: {e}")
