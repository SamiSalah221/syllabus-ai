"""Reading a syllabus whatever file it arrived as.

The rule is that anything a course attaches gets read. A real course (CSE 330 at
ASU) attaches its syllabus as a Word document, and because the client only ever
sent PDFs, the file was dropped and the course was answered from the one
paragraph on the page. The student is not going to convert it first.

Type is decided by the bytes, never by the file name. A name is whatever the
instructor typed, and an upload endpoint that trusts an extension is deciding how
to parse untrusted input based on untrusted input.

Word files are read with the standard library. A .docx is a zip holding XML, and
the part that matters is one document, so pulling the text out of it is a few
lines and no new dependency in an image whose size is paid on every cold start.
"""

import io
import logging
import re
import zipfile
from xml.etree import ElementTree

from src.pdf import MAX_BYTES, PdfTooLarge, PdfUnreadable
from src.pdf import extract_text as extract_pdf_text

logger = logging.getLogger(__name__)

# The names the rest of the code raises and catches. The PDF ones are kept as
# aliases because they are what src/api.py already handles, and a rename that
# changes behaviour is not a rename.
DocumentTooLarge = PdfTooLarge
DocumentUnreadable = PdfUnreadable

# WordprocessingML. Every tag in a .docx body carries this namespace.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# Word documents that came from a template often carry angle bracket
# placeholders the instructor never filled in. They are noise to a reader and to
# a model, but harmless, so they are left alone here and handled by extraction.


def sniff(data: bytes) -> str:
    """What kind of file this is, by its first bytes. "pdf", "docx", or "unknown"."""
    if data[:5] == b"%PDF-":
        return "pdf"

    # Every Office Open XML file is a zip. Only one of them is a Word document,
    # so look inside rather than trusting the zip magic alone: a .xlsx and a
    # .pptx start with exactly the same four bytes.
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            return "unknown"
        if "word/document.xml" in names:
            return "docx"

    return "unknown"


def _text_of_paragraph(paragraph: ElementTree.Element) -> str:
    """The visible text of one paragraph, tabs and line breaks included."""
    pieces: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{_W}t":
            pieces.append(node.text or "")
        elif node.tag == f"{_W}tab":
            pieces.append("\t")
        elif node.tag == f"{_W}br":
            pieces.append("\n")
    return "".join(pieces)


def extract_docx_text(data: bytes) -> str:
    """Return the text of a Word document, tables included.

    Table rows are kept on one line with tabs between the cells, because a
    grading table read column by column is a list of numbers with nothing to
    attach them to. The whole point of reading the file is the grading table.
    """
    if len(data) > MAX_BYTES:
        raise DocumentTooLarge(
            f"That file is {len(data) / 1024 / 1024:.1f} MB. The limit is "
            f"{MAX_BYTES // 1024 // 1024} MB."
        )

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as e:
        raise DocumentUnreadable("That file could not be read as a Word document.") from e

    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as e:
        raise DocumentUnreadable("That Word document is damaged.") from e

    body = root.find(f"{_W}body")
    if body is None:
        raise DocumentUnreadable("That Word document has no readable content.")

    lines: list[str] = []
    for block in body:
        if block.tag == f"{_W}p":
            lines.append(_text_of_paragraph(block))
        elif block.tag == f"{_W}tbl":
            for row in block.findall(f"{_W}tr"):
                cells = [
                    " ".join(
                        _text_of_paragraph(p).strip()
                        for p in cell.findall(f"{_W}p")
                    ).strip()
                    for cell in row.findall(f"{_W}tc")
                ]
                if any(cells):
                    lines.append("\t".join(cells))

    text = "\n".join(line.rstrip() for line in lines)
    # Collapse the runs of blank lines Word leaves behind, which otherwise eat
    # into the extraction character budget for nothing.
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if not text:
        raise DocumentUnreadable(
            "No text found in that Word document. If it is only images, it needs "
            "to be read some other way."
        )

    return text


def extract_any(data: bytes, filename: str = "") -> str:
    """Text out of whatever this file is, or a message safe to show a user."""
    kind = sniff(data)

    if kind == "pdf":
        return extract_pdf_text(data)
    if kind == "docx":
        return extract_docx_text(data)

    # The name is only ever used to explain the refusal, never to decide.
    described = f" ({filename})" if filename else ""
    if data[:4] == b"PK\x03\x04":
        raise DocumentUnreadable(
            f"That file{described} is an Office file, but not a Word document. "
            "SyllabusAI reads PDF and Word files."
        )
    if data[:5] == b"{\\rtf" or filename.lower().endswith(".doc"):
        raise DocumentUnreadable(
            f"That file{described} is in an older Word format. Saving it as a "
            "PDF or a .docx will work."
        )
    raise DocumentUnreadable(
        f"That file{described} is not a PDF or a Word document, so there is "
        "nothing to read in it."
    )
