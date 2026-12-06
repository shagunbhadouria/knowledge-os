"""Tests for app/ingestion/file_extractor.py using real PDF/DOCX bytes."""

from __future__ import annotations

import pytest

from app.ingestion.file_extractor import (
    extract_text,
    file_hash,
    validate_upload,
)
from app.ingestion.testing_support import make_docx, make_pdf
from app.shared.constants import BYTES_PER_MB, MAX_UPLOAD_FILE_SIZE_MB
from app.shared.errors import (
    FileTooLargeError,
    UnsupportedFormatError,
    ValidationError,
)


def test_pdf_text_is_extracted() -> None:
    assert "Hello OmniRAG" in extract_text("notes.pdf", make_pdf("Hello OmniRAG"))


def test_docx_paragraphs_and_tables_are_extracted() -> None:
    content = make_docx(["Intro paragraph."], table=[["Name", "Role"], ["Ada", "Dev"]])
    text = extract_text("notes.docx", content)
    assert "Intro paragraph." in text
    assert "Ada | Dev" in text


def test_extension_is_case_insensitive() -> None:
    assert validate_upload("NOTES.PDF", make_pdf("x")) == "pdf"


def test_unsupported_extension_is_rejected() -> None:
    with pytest.raises(UnsupportedFormatError):
        validate_upload("notes.txt", b"plain text")


def test_missing_extension_is_rejected() -> None:
    with pytest.raises(UnsupportedFormatError):
        validate_upload("README", b"x")


def test_renamed_executable_is_rejected_by_magic_bytes() -> None:
    with pytest.raises(UnsupportedFormatError):
        validate_upload("evil.pdf", b"MZ\x90\x00 not a pdf")
    with pytest.raises(UnsupportedFormatError):
        validate_upload("evil.docx", b"%PDF-1.4 actually a pdf")


def test_oversized_file_is_rejected_with_file_too_large() -> None:
    big = b"%PDF-" + b"0" * (MAX_UPLOAD_FILE_SIZE_MB * BYTES_PER_MB)
    with pytest.raises(FileTooLargeError):
        validate_upload("big.pdf", big)


def test_empty_file_is_rejected() -> None:
    with pytest.raises(ValidationError):
        validate_upload("a.pdf", b"")


def test_pdf_with_no_text_is_rejected_not_silently_empty() -> None:
    with pytest.raises(ValidationError, match="No extractable text"):
        extract_text("blank.pdf", make_pdf(""))


def test_corrupt_docx_is_a_validation_error_not_a_500() -> None:
    with pytest.raises(ValidationError):
        extract_text("bad.docx", b"PK\x03\x04 truncated garbage")


def test_corrupt_pdf_is_a_validation_error_not_a_500() -> None:
    with pytest.raises(ValidationError):
        extract_text("bad.pdf", b"%PDF-1.4 this is not really a pdf body")


def test_file_hash_is_stable_and_content_sensitive() -> None:
    assert file_hash(b"abc") == file_hash(b"abc")
    assert file_hash(b"abc") != file_hash(b"abd")
    assert len(file_hash(b"abc")) == 64
