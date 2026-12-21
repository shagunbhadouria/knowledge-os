"""Text extraction for uploaded PDF and DOCX files (Blueprint Phase 5).

pypdf and python-docx are pure Python - no Java sidecar (Blueprint 2.2).
Validation (format, size, magic bytes, encryption, empty text) happens
here, at the boundary (R-31), and raises the locked API error codes.
"""

from __future__ import annotations

import hashlib
import io

from docx import Document
from pypdf import PdfReader

from app.shared.constants import (
    BYTES_PER_MB,
    MAX_UPLOAD_FILE_SIZE_MB,
    SUPPORTED_UPLOAD_FORMATS,
)
from app.shared.errors import (
    FileTooLargeError,
    UnsupportedFormatError,
    ValidationError,
)

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK"


def file_extension(filename: str) -> str:
    """Lower-cased extension without the dot ('' if none)."""

    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def file_hash(content: bytes) -> str:
    """SHA-256 hex digest - the file's stable id and dedup key
    (Blueprint 2.3: external_id is 'file hash' for uploads)."""

    return hashlib.sha256(content).hexdigest()


def validate_upload(filename: str, content: bytes) -> str:
    """Validate an upload and return its normalised extension.

    Raises UnsupportedFormatError (400), FileTooLargeError (413) or
    ValidationError (400). Checks magic bytes, not just the extension -
    a renamed .exe must not reach a parser.
    """

    extension = file_extension(filename)
    if extension not in SUPPORTED_UPLOAD_FORMATS:
        raise UnsupportedFormatError(
            f"Unsupported file format '.{extension}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_UPLOAD_FORMATS))}."
        )
    if len(content) > MAX_UPLOAD_FILE_SIZE_MB * BYTES_PER_MB:
        raise FileTooLargeError(f"File exceeds {MAX_UPLOAD_FILE_SIZE_MB}MB limit.")
    if not content:
        raise ValidationError("Uploaded file is empty.")
    magic = _PDF_MAGIC if extension == "pdf" else _ZIP_MAGIC
    if not content.startswith(magic):
        raise UnsupportedFormatError(
            f"File content does not match its '.{extension}' extension."
        )
    return extension


def _extract_pdf(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ValidationError("Encrypted PDFs are not supported.")
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        # Map all parser errors (including PackageNotFoundError) to ValidationError
        raise ValidationError("PDF could not be read - file may be corrupt.") from exc
    return "\n\n".join(pages)


def _extract_docx(content: bytes) -> str:
    try:
        document = Document(io.BytesIO(content))
    except Exception as exc:
        # Map all parser errors (including PackageNotFoundError) to ValidationError
        raise ValidationError("DOCX could not be read - file may be corrupt.") from exc
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n\n".join(parts)


def extract_text(filename: str, content: bytes) -> str:
    """Validate then extract plain text. Raises ValidationError when the
    file parses but holds no extractable text (e.g. a scanned PDF -
    OCR is out of scope for v1)."""

    extension = validate_upload(filename, content)
    text = _extract_pdf(content) if extension == "pdf" else _extract_docx(content)
    if not text.strip():
        raise ValidationError(
            "No extractable text found - scanned/image-only files are not supported."
        )
    return text
