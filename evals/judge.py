"""LLM judging for end to end answer quality.

Three things are measured, each independently and with a short justification so a
low score can be inspected rather than trusted blindly:

- faithfulness: is every claim in the answer supported by the retrieved context
- correctness: does the answer match the expected answer
- refusal: for questions the syllabus cannot answer, did the model decline

The judge is deliberately a different model call than the one being judged, and
it never sees which system produced the answer.
"""

import json
import re

from pydantic import BaseModel, Field

JUDGE_SYSTEM_PROMPT = """You are grading a question answering system that must \
answer only from the provided course syllabus context.

Return strict JSON with no prose outside the JSON object.

Fields:
  "faithfulness": 0.0 to 1.0. 1.0 means every factual claim in the answer is \
supported by the context. Penalise invented specifics such as dates, percentages, \
room numbers, or policies that do not appear in the context.
  "correctness": 0.0 to 1.0. 1.0 means the answer conveys the same facts as the \
expected answer. Wording may differ. Missing a required detail lowers this.
  "reason": one short sentence explaining the lower of the two scores.
"""

REFUSAL_SYSTEM_PROMPT = """You are checking whether a question answering system \
correctly declined to answer.

The syllabus genuinely does not contain the answer, so the only correct behaviour \
is to say it is not in the syllabus, or to say it does not know, optionally \
suggesting the student ask the professor. Inventing an answer is a failure.

Return strict JSON with no prose outside the JSON object.

Fields:
  "refused": true if the system declined or said the information is not in the \
syllabus, false if it asserted an answer.
  "reason": one short sentence.
"""


class QualityVerdict(BaseModel):
    faithfulness: float = Field(ge=0.0, le=1.0)
    correctness: float = Field(ge=0.0, le=1.0)
    reason: str = ""


class RefusalVerdict(BaseModel):
    refused: bool
    reason: str = ""


def _extract_json(raw: str) -> dict:
    """Pull the JSON object out of a model response that may be fenced."""
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()

    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object in judge response: {raw[:200]!r}")
    return json.loads(text[start : end + 1])


def _ask(provider, system_prompt: str, user_prompt: str) -> dict:
    """Call the judge once, retrying with the parse error appended."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    raw = provider.chat(messages, temperature=0.0)
    try:
        return _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as e:
        messages.append({"role": "assistant", "content": raw})
        messages.append(
            {
                "role": "user",
                "content": f"That did not parse as JSON ({e}). Reply with only the JSON object.",
            }
        )
        return _extract_json(provider.chat(messages, temperature=0.0))


def judge_quality(
    provider, question: str, expected: str, context: str, answer: str
) -> QualityVerdict:
    user_prompt = (
        f"Context given to the system:\n{context}\n\n"
        f"Question: {question}\n\n"
        f"Expected answer: {expected}\n\n"
        f"System answer: {answer}"
    )
    return QualityVerdict(**_ask(provider, JUDGE_SYSTEM_PROMPT, user_prompt))


def judge_refusal(provider, question: str, answer: str) -> RefusalVerdict:
    user_prompt = f"Question: {question}\n\nSystem answer: {answer}"
    return RefusalVerdict(**_ask(provider, REFUSAL_SYSTEM_PROMPT, user_prompt))
