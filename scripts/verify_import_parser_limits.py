"""Exercise bounded parsing for untrusted operations-data imports."""

from __future__ import annotations

import io
import sys
import types
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document

from yunyu_shortvideo_factory.agent_data import MAX_REFERENCE_TEXT_CHARS, _reference_text, analyze_uploaded_file


def expect_rejected(filename: str, data: bytes) -> None:
    try:
        analyze_uploaded_file(filename, data)
    except ValueError:
        return
    raise AssertionError(f"{filename} was accepted despite parser limits")


def compressed_archive() -> bytes:
    payload = io.BytesIO()
    with ZipFile(payload, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("xl/sharedStrings.xml", b"0" * (2 * 1024 * 1024))
    return payload.getvalue()


def docx_text_limit() -> None:
    document = Document()
    # Vary the text so this exercises extraction truncation rather than the
    # separate compression-ratio rejection.
    text = "".join(f"{index:06x}" for index in range((MAX_REFERENCE_TEXT_CHARS + 2_000) // 6 + 1))
    document.add_paragraph(text)
    payload = io.BytesIO()
    document.save(payload)
    text = _reference_text(".docx", payload.getvalue())
    assert len(text) == MAX_REFERENCE_TEXT_CHARS


def pdf_page_limit() -> None:
    class FakeReader:
        def __init__(self, _source) -> None:
            self.pages = [object()] * 501

    original = sys.modules.get("pypdf")
    sys.modules["pypdf"] = types.SimpleNamespace(PdfReader=FakeReader)
    try:
        expect_rejected("over-pages.pdf", b"%PDF-1.4")
    finally:
        if original is None:
            sys.modules.pop("pypdf", None)
        else:
            sys.modules["pypdf"] = original


def main() -> None:
    archive = compressed_archive()
    expect_rejected("compressed.xlsx", archive)
    expect_rejected("compressed.docx", archive)
    expect_rejected("nested.json", ("[" * 5_000 + "0" + "]" * 5_000).encode("ascii"))
    docx_text_limit()
    pdf_page_limit()
    print("import parser limit checks: PASS")


if __name__ == "__main__":
    main()
