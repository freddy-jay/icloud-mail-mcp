"""Turn an attachment into something Claude can read: text, or an image.

Supported: text-like files, PDF (text only, via pypdf), PNG/JPEG/GIF/WebP images.
Everything else is refused with a clear message. Nothing is written to disk.
"""

import io
import logging
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .mail_reader import AttachmentData, html_to_text

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 100
_TEXT_TYPES = {"application/json", "application/xml"}
_IMAGE_FORMATS = {"image/png": "png", "image/jpeg": "jpeg", "image/gif": "gif", "image/webp": "webp"}

# pypdf logs parser warnings; keep them out of Claude desktop's log files.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


class UnsupportedAttachment(Exception):
    pass


@dataclass(frozen=True)
class TextData:
    text: str
    truncated: bool


@dataclass(frozen=True)
class ImageData:
    data: bytes
    format: str


def _capped(text: str, max_chars: int) -> TextData:
    return TextData(text[:max_chars], len(text) > max_chars)


def _pdf_text(data: bytes, max_chars: int) -> TextData:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnsupportedAttachment("This PDF is encrypted; its text cannot be read.")
        parts, length = [], 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            text = page.extract_text() or ""
            parts.append(text)
            length += len(text)
            if length > max_chars:
                break
    except UnsupportedAttachment:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        raise UnsupportedAttachment("This PDF could not be read; it may be damaged.") from None
    text = "\n\n".join(parts).strip()
    result = _capped(text, max_chars)
    if len(reader.pages) > MAX_PDF_PAGES and not result.truncated:
        result = TextData(result.text, True)
    return result


def render(att: AttachmentData, max_chars: int) -> TextData | ImageData:
    ctype = att.content_type.lower()
    if ctype in _IMAGE_FORMATS:
        if len(att.data) > MAX_IMAGE_BYTES:
            raise UnsupportedAttachment("Image is larger than 5 MB.")
        return ImageData(att.data, _IMAGE_FORMATS[ctype])
    if ctype == "application/pdf":
        return _pdf_text(att.data, max_chars)
    if ctype.startswith("text/") or ctype in _TEXT_TYPES:
        text = att.data.decode("utf-8", "replace")
        return _capped(html_to_text(text) if ctype == "text/html" else text, max_chars)
    raise UnsupportedAttachment(
        f"Attachment type {ctype} is not supported. Supported: text, PDF, PNG, JPEG, GIF, WebP."
    )
