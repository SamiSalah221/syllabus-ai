import json

import requests
import streamlit as st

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
        ["Canvas LMS", "Paste syllabus text"],
        help="Use Canvas to pull your real syllabus, or paste text for a demo.",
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

    else:  # Paste syllabus text
        course_name = st.text_input("Course name", value="Demo Course")
        course_id = st.number_input("Course ID (any number)", value=99999, step=1)
        syllabus_text = st.text_area(
            "Paste your syllabus text here",
            height=200,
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
                        timeout=60,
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
