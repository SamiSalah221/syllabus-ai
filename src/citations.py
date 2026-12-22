"""Taking the model's citation marks out of answers.

The current model was trained to cite a search tool and writes marks into its
prose: \u3010Source 1\u3011, \u30101\u2020L3-L5\u3011, (Source 4), *(Source 1)*,
[Source 2 - Syllabus].
Nothing in the panel can follow them, so to a student they are noise. The prompt
asks it not to, and this is for when it does anyway.
"""

import re
from collections.abc import Iterable, Iterator

_CLOSERS = {"\u3010": "\u3011", "(": ")", "[": "]"}

# Longer than any mark seen. A bracket still open past this is ordinary text, and
# holding it any longer would make the answer appear to stall.
MAX_MARK_CHARS = 120

# The lenticular brackets are ordinary punctuation in Japanese and Chinese
# headings, so only the shapes a citation takes are removed: "Source 1",
# anything with a dagger, or bare source numbers.
_LENTICULAR = re.compile(
    r"\s*sources?\s*:?\s*\d.*|[^\u2020]{0,30}\u2020.*|\s*\d{1,3}(?:\s*[,;]\s*\d{1,3})*\s*",
    re.IGNORECASE,
)

# Round and square brackets are everywhere in ordinary writing, so what is inside
# has to be "Source" and numbers, optionally followed by a label set off by a
# dash, colon or dagger. "(Source code)" and "(see Source 1 textbook)" stay.
_NUMBERS = (
    r"\s*sources?\s+\d{1,3}(?:\s*(?:,|;|&|and\b)\s*(?:sources?\s+)?\d{1,3})*"
)
_ROUND = re.compile(
    _NUMBERS + r"(?:\s*[-:\u2013\u2020][^()]{0,60})?\s*", re.IGNORECASE
)
# A label inside square brackets may carry its own round ones, because that is
# how the passages are labelled for a question over several courses.
_SQUARE = re.compile(_NUMBERS + r"(?:\s*[-:\u2013\u2020].*)?\s*", re.IGNORECASE)

# What the inside of a round or square bracket must look like so far to be worth
# holding. Anything else is released at once, so ordinary asides do not stall.
_STARTED = re.compile(r"sources?\s*|sources?\s+\d.*", re.IGNORECASE)


def _is_mark(opener: str, body: str) -> bool:
    pattern = {"(": _ROUND, "[": _SQUARE}.get(opener, _LENTICULAR)
    return pattern.fullmatch(body) is not None


def _may_be_mark(held: str) -> bool:
    opener, body = held[0], held[1:].lstrip()
    if opener == "\u3010":
        return True
    if opener == "(" and "(" in body:
        return False
    return "source".startswith(body.lower()) or _STARTED.fullmatch(body) is not None


class _Filter:
    """One character at a time, so where a token happens to split cannot matter."""

    def __init__(self) -> None:
        self.out: list[str] = []
        # Spaces and asterisks that belong to a mark if one comes straight after.
        self.gap = ""
        self.stars = ""
        # An opening bracket and what has followed it.
        self.held = ""
        # After a mark wrapped in asterisks: how many of the closing ones are in.
        self.closing: int | None = None

    def feed(self, char: str) -> None:
        if self.closing is not None:
            if char == "*":
                self.closing += 1
                if self.closing == len(self.stars):
                    self.gap, self.stars, self.closing = "", "", None
                return
            self._unpaired()

        if self.held:
            self._inside(char)
        elif char in _CLOSERS:
            self.held = char
        elif char == "*":
            self.stars += char
        elif char in " \t":
            if self.stars:
                self.release()
            self.gap += char
        else:
            self.release()
            self.out.append(char)

    def _inside(self, char: str) -> None:
        opener = self.held[0]
        if char == _CLOSERS[opener]:
            if _is_mark(opener, self.held[1:]):
                self.held = ""
                if self.stars:
                    self.closing = 0
                else:
                    self.gap = ""
            else:
                self.held += char
                self.release()
        elif (
            char == "\n"
            or (char == opener == "\u3010")
            or len(self.held) > MAX_MARK_CHARS
            or not _may_be_mark(self.held + char)
        ):
            # Proved not to be a mark, and this character may start one.
            self.release()
            self.feed(char)
        else:
            self.held += char

    def _unpaired(self) -> None:
        """The asterisks before a mark turned out to close something else."""
        self.out.append(self.stars + "*" * (self.closing or 0))
        self.gap, self.stars, self.closing = "", "", None

    def release(self) -> None:
        """Let go of everything pending as the ordinary text it was."""
        if self.closing is not None:
            self._unpaired()
        self.out.append(self.gap + self.stars + self.held)
        self.gap, self.stars, self.held = "", "", ""

    def take(self) -> str:
        text = "".join(self.out)
        self.out.clear()
        return text


def strip_stream(pieces: Iterable[str]) -> Iterator[str]:
    """Pass fragments through, holding back only what might still be a mark."""
    marks = _Filter()
    try:
        for piece in pieces:
            for char in piece:
                marks.feed(char)
            if text := marks.take():
                yield text
    except Exception:
        # A provider that dies mid answer must not take held text with it.
        marks.release()
        if text := marks.take():
            yield text
        raise

    marks.release()
    if text := marks.take():
        yield text


def strip_citations(text: str) -> str:
    """The same rules for a whole answer, so the two paths cannot disagree."""
    return "".join(strip_stream([text]))
