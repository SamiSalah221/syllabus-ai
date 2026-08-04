import io

import pytest

from src.calendar_export import to_ics
from src.extraction import CourseSummary
from src.pdf import MAX_BYTES, PdfTooLarge, PdfUnreadable, extract_text


def _summary(**overrides):
    payload = {
        "course_id": 310,
        "course_name": "CSE 310",
        "key_dates": [
            {"title": "Midterm Exam", "date": "2026-03-11", "kind": "exam"},
            {
                "title": "Final Exam",
                "date": "2026-05-04",
                "kind": "exam",
                "detail": "9:50 AM to 11:40 AM",
            },
        ],
    }
    payload.update(overrides)
    return CourseSummary(**payload)


def test_ics_is_a_valid_calendar_with_one_event_per_date():
    text = to_ics(_summary()).decode()

    assert text.startswith("BEGIN:VCALENDAR")
    assert text.strip().endswith("END:VCALENDAR")
    assert text.count("BEGIN:VEVENT") == 2


def test_ics_uses_the_date_from_the_syllabus():
    text = to_ics(_summary()).decode()

    assert "DTSTART;VALUE=DATE:20260311" in text
    # An all day event ends on the following day per RFC 5545.
    assert "DTEND;VALUE=DATE:20260312" in text


def test_ics_titles_include_the_course():
    text = to_ics(_summary()).decode().replace("\r\n ", "")

    assert "CSE 310: Midterm Exam" in text


def test_ics_carries_the_detail_into_the_description():
    text = to_ics(_summary()).decode().replace("\r\n ", "")

    assert "9:50 AM to 11:40 AM" in text


def test_ics_uids_are_stable_so_reimporting_updates_events():
    first = to_ics(_summary()).decode()
    again = to_ics(_summary()).decode()

    assert "UID:310-0@syllabusai" in first
    assert "UID:310-0@syllabusai" in again


def test_ics_with_no_dates_is_still_a_valid_empty_calendar():
    text = to_ics(_summary(key_dates=[])).decode()

    assert "BEGIN:VCALENDAR" in text
    assert "BEGIN:VEVENT" not in text


def one_page_pdf(text: str) -> bytes:
    """Build a real single page PDF, xref and all.

    Written by hand rather than with a PDF library so the tests exercise the
    actual parser without adding a dependency that only tests would use.
    """
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length " + str(len(content)).encode() + b">>stream\n" + content + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj" + body + b"endobj\n"

    xref_at = len(out)
    size = str(len(objects) + 1).encode()
    out += b"xref\n0 " + size + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += ("%010d 00000 n \n" % offset).encode()
    out += (
        b"trailer<</Size " + size + b"/Root 1 0 R>>\nstartxref\n"
        + str(xref_at).encode()
        + b"\n%%EOF"
    )
    return bytes(out)


def test_extract_text_reads_a_real_pdf():
    text = extract_text(one_page_pdf("Midterm Exam: March 11, 2026"))

    assert "Midterm Exam" in text
    assert "March 11, 2026" in text


def test_extract_text_rejects_an_oversized_file():
    with pytest.raises(PdfTooLarge, match="limit is"):
        extract_text(b"x" * (MAX_BYTES + 1))


def test_extract_text_rejects_a_file_that_is_not_a_pdf():
    with pytest.raises(PdfUnreadable, match="could not be read"):
        extract_text(b"this is plainly not a pdf")


def test_extract_text_explains_an_image_only_pdf():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)

    # A scan has pages but no text layer, which is worth saying plainly.
    with pytest.raises(PdfUnreadable, match="OCR"):
        extract_text(buffer.getvalue())
