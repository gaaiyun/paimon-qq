from __future__ import annotations

import base64

import pytest

from paimon_gateway.independent.attachments import extract_document_text


def data_url(mime: str, content: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"


def test_extracts_utf8_text_without_persisting_binary() -> None:
    assert extract_document_text(
        data_url("text/plain", "手机和桌面文档".encode()),
        "notes.txt",
    ) == "手机和桌面文档"


def test_rejects_executable_document_type() -> None:
    with pytest.raises(ValueError, match="not supported"):
        extract_document_text(
            data_url("application/x-msdownload", b"MZ"),
            "malware.exe",
        )
