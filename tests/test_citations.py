"""Citation marks come out of answers, however the tokens happen to split."""

import pytest

from src.citations import strip_citations, strip_stream

OPEN, CLOSE, DAGGER = "\u3010", "\u3011", "\u2020"


def mark(body):
    return f"{OPEN}{body}{CLOSE}"


MARKS = [
    mark("Source 1"),
    mark(f"1{DAGGER}L3-L5"),
    mark(f"Source 1{DAGGER}lines 3"),
    mark(f"4:0{DAGGER}source"),
    mark("Source 1 - Syllabus"),
    mark("2"),
    "(Source 1)",
    "(Source 4)",
    "(source 12)",
    "(Sources 1, 3)",
    "(Source 1 and Source 2)",
    "(Source 1 - Syllabus)",
    "*(Source 1)*",
    "**(Sources 1, 3)**",
    "[Source 2]",
    "[Source 2 - Assignment]",
    "[Source 2 - CSE 310 Data Structures (Syllabus)]",
    "*[Source 3]*",
    mark("Source 1") + mark("Source 2"),
    "(Source 1) (Source 4)",
]

ORDINARY = [
    "(Source code)",
    "(see Source 1 textbook)",
    "(Source 1 textbook)",
    "(Source)",
    "(25 percent)",
    "(1)",
    "[1]",
    "[Sources are listed below]",
    "f(x) = [a, b]",
    "**Midterm** is *Friday*",
    "* a bullet\n* another",
    mark("\u91cd\u8981"),
    f"{OPEN}never closed",
    f"ends on {OPEN}",
    "ends on (",
    "ends on (Source",
    "ends on *",
    "ends on a space ",
    f"{OPEN}not one\nbecause of the line break{CLOSE}",
    f"{OPEN}{'x' * 200}{CLOSE}",
    "a (bracket (inside) another)",
]


def _every_split(text):
    """The text in one piece, in two at every point, and a character at a time."""
    yield [text]
    for i in range(1, len(text)):
        yield [text[:i], text[i:]]
    yield list(text)


@pytest.mark.parametrize("citation", MARKS)
def test_a_mark_is_removed_at_every_split(citation):
    text = f"The midterm is March 11 {citation}. It counts."

    for pieces in _every_split(text):
        assert "".join(strip_stream(pieces)) == "The midterm is March 11. It counts."


@pytest.mark.parametrize("ordinary", ORDINARY)
def test_ordinary_text_survives_every_split(ordinary):
    for pieces in _every_split(ordinary):
        assert "".join(strip_stream(pieces)) == ordinary


@pytest.mark.parametrize(
    "text, expected",
    [
        ("**Due March 11**(Source 1).", "**Due March 11**."),
        ("**March 11** *(Source 1)*", "**March 11**"),
        ("(Source 1) The midterm", " The midterm"),
        (f"Late work {mark('Source 2')} loses ten percent", "Late work loses ten percent"),
    ],
)
def test_the_text_around_a_mark_is_left_readable(text, expected):
    for pieces in _every_split(text):
        assert "".join(strip_stream(pieces)) == expected


def test_an_ordinary_aside_is_not_held_until_it_closes():
    stream = strip_stream(iter(["Due (see the", " schedule) Friday"]))

    assert next(stream) == "Due (see the"


def test_held_text_is_not_lost_when_the_provider_dies():
    def dying():
        yield f"Due Friday {OPEN}Sour"
        raise RuntimeError("provider died")

    seen = []
    with pytest.raises(RuntimeError):
        for piece in strip_stream(dying()):
            seen.append(piece)

    assert "".join(seen) == f"Due Friday {OPEN}Sour"


def test_the_plain_path_uses_the_same_rules():
    assert strip_citations(f"March 11 {mark('Source 1')}.") == "March 11."
    assert strip_citations("") == ""
