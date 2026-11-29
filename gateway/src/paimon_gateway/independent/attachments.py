from __future__ import annotations

import base64
import binascii
import io
import json
from pathlib import Path

from docx import Document
from pypdf import PdfReader

MAX_DOCUMENT_BYTES = 6 * 1024 * 1024
MAX_EXTRACTED_CHARS = 120_000
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json"}


def _decode_data_url(value: str) -> tuple[str, bytes]:
    header, separator, encoded = value.partition(",")
    if not separator or not header.startswith("data:") or ";base64" not in header:
        raise ValueError("A base64 document data URL is required")
    mime = header[5:].split(";", 1)[0].lower()
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Document base64 is invalid") from exc
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError("Document is too large")
    return mime, content


def extract_document_text(data_url: str, filename: str) -> str:
    mime, content = _decode_data_url(data_url)
    extension = Path(filename).suffix.lower()
    if extension in TEXT_EXTENSIONS and mime in {
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/json",
        "application/octet-stream",
    }:
        text = content.decode("utf-8-sig")
        if extension == ".json":
            json.loads(text)
    elif extension == ".pdf" and mime == "application/pdf":
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 200:
            raise ValueError("PDF has too many pages")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif extension == ".docx" and mime in {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    }:
        document = Document(io.BytesIO(content))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    else:
        raise ValueError("Document type is not supported")
    text = text.strip()
    if not text:
        raise ValueError("Document contains no extractable text")
    return text[:MAX_EXTRACTED_CHARS]
