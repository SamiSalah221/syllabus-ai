"""PDF text extraction.

Most syllabi are handed out as PDFs, so this is how a student uses the project
without Canvas at all. Limits are enforced before parsing because a PDF is an
untrusted input and pypdf will happily work through an enormous one.
"""

import io
import logging

from pypdf import PdfReader

logger = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 100


class PdfTooLarge(ValueError):
    pass


class PdfUnreadable(ValueError):
    pass


def extract_text(data: bytes) -> str:
    """Return the text of a PDF, or raise with a message safe to show a user."""
    if len(data) > MAX_BYTES:
        raise PdfTooLarge(
            f"That PDF is {len(data) / 1024 / 1024:.1f} MB. The limit is "
            f"{MAX_BYTES // 1024 // 1024} MB."
        )

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as e:
        raise PdfUnreadable("That file could not be read as a PDF.") from e

    if len(reader.pages) > MAX_PAGES:
        raise PdfTooLarge(
            f"That PDF has {len(reader.pages)} pages. The limit is {MAX_PAGES}."
        )

    parts = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            parts.append(page.extract_text() or "")
        except Exception as e:
            logger.warning(f"Could not extract page {number}: {e}")

    text = "\n\n".join(part.strip() for part in parts if part.strip())

    if not text.strip():
        raise PdfUnreadable(
            "No text found in that PDF. If it is a scan, it needs OCR first."
        )

    return text
