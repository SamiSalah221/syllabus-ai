"""Reading a syllabus whatever file it arrived as.

The Word document case is here because a real course attached one and the
extension dropped it silently, answering from the paragraph on the page instead.
"""

import io
import zipfile

import pytest

from src.documents import (
    DocumentTooLarge,
    DocumentUnreadable,
    extract_any,
    extract_docx_text,
    sniff,
)
from tests.test_calendar_and_pdf import one_page_pdf

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(body_xml: str) -> bytes:
    """A .docx holding exactly the body given, built without any dependency."""
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body>{body_xml}</w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"/>',
        )
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def table(rows: list[list[str]]) -> str:
    cells = "".join(
        "<w:tr>" + "".join(f"<w:tc>{paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>"
        for row in rows
    )
    return f"<w:tbl>{cells}</w:tbl>"


def test_a_pdf_is_recognised_by_its_bytes():
    assert sniff(one_page_pdf("Anything")) == "pdf"


def test_a_word_document_is_recognised_by_what_is_inside_the_zip():
    assert sniff(docx(paragraph("Syllabus"))) == "docx"


def test_another_office_file_is_not_mistaken_for_a_word_document():
    """A .xlsx and a .pptx start with the same four bytes as a .docx."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")

    assert sniff(buffer.getvalue()) == "unknown"


def test_plain_bytes_are_not_a_document():
    assert sniff(b"Just some text, honestly") == "unknown"
    assert sniff(b"") == "unknown"


def test_the_text_of_a_word_syllabus_comes_out():
    data = docx(paragraph("CSE 330 Operating Systems") + paragraph("Midterm: March 11, 2026"))

    text = extract_docx_text(data)

    assert "CSE 330 Operating Systems" in text
    assert "Midterm: March 11, 2026" in text


def test_a_grading_table_keeps_each_row_on_one_line():
    """A table read column by column is numbers with nothing to attach them to."""
    data = docx(
        table(
            [
                ["Component", "Weight"],
                ["Projects", "40 percent"],
                ["Final Exam", "30 percent"],
            ]
        )
    )

    text = extract_docx_text(data)

    assert "Projects\t40 percent" in text
    assert "Final Exam\t30 percent" in text


def test_tabs_and_line_breaks_inside_a_paragraph_survive():
    data = docx('<w:p><w:r><w:t>Office hours:</w:t><w:tab/><w:t>Tuesday</w:t></w:r></w:p>')

    assert "Office hours:\tTuesday" in extract_docx_text(data)


def test_a_word_document_with_no_text_says_so():
    with pytest.raises(DocumentUnreadable, match="No text found"):
        extract_docx_text(docx(paragraph("") + paragraph("   ")))


def test_something_that_is_not_a_zip_is_not_a_word_document():
    with pytest.raises(DocumentUnreadable, match="could not be read as a Word document"):
        extract_docx_text(b"not a zip at all")


def test_a_file_over_the_size_limit_is_refused_before_it_is_parsed():
    with pytest.raises(DocumentTooLarge):
        extract_docx_text(b"PK\x03\x04" + b"x" * (11 * 1024 * 1024))


def test_extract_any_reads_both_kinds():
    assert "Midterm" in extract_any(one_page_pdf("Midterm is March 11"), "syllabus.pdf")
    assert "Midterm" in extract_any(docx(paragraph("Midterm is March 11")), "syllabus.docx")


def test_extract_any_decides_on_bytes_rather_than_the_name():
    """An upload endpoint that trusts a file extension is trusting the caller."""
    pdf_bytes = one_page_pdf("Really a PDF")

    assert "Really a PDF" in extract_any(pdf_bytes, "actually_a_word_file.docx")


def test_an_old_word_format_says_what_to_do_about_it():
    with pytest.raises(DocumentUnreadable, match="older Word format"):
        extract_any(b"{\\rtf1 old", "syllabus.doc")


def test_anything_else_is_refused_with_a_sentence_a_student_can_act_on():
    with pytest.raises(DocumentUnreadable, match="not a PDF or a Word document"):
        extract_any(b"\x89PNG\r\n\x1a\n", "schedule.png")
