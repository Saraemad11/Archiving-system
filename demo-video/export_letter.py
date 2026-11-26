"""Exports, from the demo COPY, the letter filmed in the walkthrough: its first page at 300 dpi (for the close-up of
the number printed inside it) and the box of that number on the page.  Run with the project venv."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
INST = Path(os.environ["EIMS_DEMO_INSTANCE"])
assert (INST / "VIDEO_CREDENTIALS.json").exists(), "demo copy only"
os.environ["EIMS_INSTANCE_DIR"] = str(INST)
sys.path.insert(0, str(HERE.parent / "backend"))
os.chdir(HERE.parent / "backend")

import fitz  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core import files as fstore  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Document, DocumentVersion, Letter, StoredFile  # noqa: E402

title = sys.argv[1]
db = SessionLocal()
lt = db.scalars(select(Letter).where(Letter.subject == title).order_by(Letter.created_at.desc())).first()
doc = db.get(Document, lt.document_id)
v = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(DocumentVersion.version_no.desc())).first()
sf = db.get(StoredFile, v.file_id)
data = fstore.read(sf)
out = HERE / "work" / "stills"
out.mkdir(parents=True, exist_ok=True)
with fitz.open(stream=data, filetype="pdf") as d:
    pg = d[0]
    zoom = 300 / 72
    pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    pix.save(out / "letter.png")
    # where the number sits — the line «صادر: <code>»: find the span carrying the code's date digits, then take every span on that baseline
    tail = lt.letter_number.split("-")[-1]
    spans = [sp for blk in pg.get_text("dict")["blocks"] for line in blk.get("lines", []) for sp in line["spans"] if sp["text"].strip()]
    hit = next(sp for sp in spans if tail in sp["text"])
    hy0, hy1 = hit["bbox"][1], hit["bbox"][3]
    row = [sp for sp in spans if hy0 - 2 <= (sp["bbox"][1] + sp["bbox"][3]) / 2 <= hy1 + 2]
    r = fitz.Rect(hit["bbox"])
    for sp in row:
        r |= fitz.Rect(sp["bbox"])
    box = [r.x0 * zoom, r.y0 * zoom, r.width * zoom, r.height * zoom]
    (out / "letter.json").write_text(json.dumps({"number": lt.letter_number, "size": [pix.width, pix.height], "number_box": box}, ensure_ascii=False), encoding="utf-8")
    print("letter page:", pix.width, "x", pix.height, "number box:", box)
