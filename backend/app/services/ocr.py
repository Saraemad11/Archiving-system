"""OCR for scanned letters and images (Arabic + English), so archive search finds words inside documents.

Uses PyMuPDF's built-in Tesseract engine; it only needs the language data files (ara/eng .traineddata)
in a tessdata folder: EIMS_TESSDATA, TESSDATA_PREFIX, <instance>/tessdata, or a Tesseract install.
Without them nothing breaks: PDFs with a text layer are still indexed, scans are queued until OCR is available.

Uploads index the text layer at once; pages without text are OCR'd by the background job `ocr_pending`.
"""
from __future__ import annotations

import os
from pathlib import Path

import fitz  # PyMuPDF
from sqlalchemy import select

from ..config import settings
from ..core import files as fstore
from ..db import SessionLocal
from ..models import DocumentText, DocumentVersion, StoredFile
from .scheduler import job

LANGS = os.environ.get("EIMS_OCR_LANGS", "ara+eng")
MIN_CHARS = 25          # a page with less text than this is treated as a scan
MAX_PAGES = 60
PER_RUN = 4             # versions per background run


def tessdata_dir() -> str | None:
    cands = [os.environ.get("EIMS_TESSDATA"), os.environ.get("TESSDATA_PREFIX"), str(settings.instance_dir / "tessdata"),
             r"C:\Program Files\Tesseract-OCR\tessdata", "/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata",
             "/usr/share/tessdata", "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"]
    for c in cands:
        if c and all(Path(c, f"{lang}.traineddata").exists() for lang in LANGS.split("+")):
            return c
    return None


def available() -> bool:
    return tessdata_dir() is not None


def _as_pdf(sf: StoredFile, data: bytes) -> fitz.Document | None:
    if sf.mime == "application/pdf":
        return fitz.open(stream=data, filetype="pdf")
    if sf.mime in fstore.IMAGE_MIMES:
        img = fitz.open(stream=data, filetype=sf.mime.split("/")[1])
        pdf = fitz.open("pdf", img.convert_to_pdf())
        img.close()
        return pdf
    return None


def needs_ocr(sf: StoredFile, data: bytes) -> bool:
    """True when the file is an image, or a PDF with at least one page that has (almost) no text layer."""
    if sf.mime in fstore.IMAGE_MIMES:
        return True
    if sf.mime != "application/pdf":
        return False
    try:
        with fitz.open(stream=data, filetype="pdf") as d:
            return any(len(d[i].get_text("text").strip()) < MIN_CHARS for i in range(min(d.page_count, MAX_PAGES)))
    except Exception:
        return False


def ocr_text(sf: StoredFile, data: bytes) -> str | None:
    td = tessdata_dir()
    if not td:
        return None
    doc = _as_pdf(sf, data)
    if doc is None:
        return None
    parts = []
    try:
        for i in range(min(doc.page_count, MAX_PAGES)):
            page = doc[i]
            layer = page.get_text("text").strip()
            if len(layer) >= MIN_CHARS:
                parts.append(layer)
                continue
            tp = page.get_textpage_ocr(language=LANGS, dpi=300, full=True, tessdata=td)
            parts.append(page.get_text("text", textpage=tp).strip())
    finally:
        doc.close()
    return "\n".join(p for p in parts if p).strip()


def status_for(db, version_id: str) -> str:
    t = db.get(DocumentText, version_id)
    if t is not None and t.method in ("ocr", "pdf_text"):
        return "done" if t.method == "ocr" else "text_layer"
    return "pending" if available() else "unavailable"


def process_version(db, v: DocumentVersion) -> bool:
    sf = db.get(StoredFile, v.file_id)
    if not sf or sf.shredded_at:
        return False
    data = fstore.read(sf)
    if not needs_ocr(sf, data):
        return False
    text = ocr_text(sf, data)
    if text is None:
        return False
    row = db.get(DocumentText, v.id)
    if row is None:
        db.add(DocumentText(version_id=v.id, document_id=v.document_id, text=text, method="ocr"))
    else:
        row.text, row.method = text, "ocr"
    return True


def pending_versions(db, limit: int = PER_RUN) -> list[DocumentVersion]:
    """Versions of scans/images with no OCR yet (text-layer-only rows of mixed PDFs are re-done once)."""
    q = (select(DocumentVersion).join(StoredFile, StoredFile.id == DocumentVersion.file_id)
         .outerjoin(DocumentText, DocumentText.version_id == DocumentVersion.id)
         .where(StoredFile.shredded_at.is_(None),
                StoredFile.mime.in_(["application/pdf", *fstore.IMAGE_MIMES]),
                (DocumentText.version_id.is_(None)) | (DocumentText.method == "pdf_text_partial"))
         .order_by(DocumentVersion.uploaded_at.desc())
         .limit(limit * 5))
    out = []
    for v in db.execute(q).scalars():
        out.append(v)
        if len(out) >= limit:
            break
    return out


_skipped: set[str] = set()  # versions checked this process run that need no OCR (pure text PDFs without a row)


@job("ocr_pending")
def ocr_pending() -> dict:
    if not available():
        return {"ocr": "unavailable"}
    db = SessionLocal()
    done = 0
    try:
        for v in pending_versions(db, PER_RUN + len(_skipped)):
            if v.id in _skipped:
                continue
            if process_version(db, v):
                done += 1
                db.commit()
            else:
                _skipped.add(v.id)
            if done >= PER_RUN:
                break
        return {"ocr_done": done}
    finally:
        db.close()
