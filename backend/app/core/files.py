"""Secure file intake, encrypted private storage, text extraction and watermarked rendering.

Intake pipeline: size limit -> extension allow-list -> magic-byte check (the
content must really be what the extension claims) -> malware heuristics (EICAR,
executables, active PDF content, Office macros) -> optional ClamAV -> encrypt ->
private storage. Files are never reachable by URL.
"""
from __future__ import annotations

import io
import re
import socket
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

from ..config import settings
from ..models import StoredFile, utcnow
from .crypto import decrypt_blob, encrypt_blob, random_token, sha256_hex
from .errors import Validation

ALLOWED = {
    "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "tif": "image/tiff", "tiff": "image/tiff", "webp": "image/webp",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "txt": "text/plain", "csv": "text/csv",
}
IMAGE_MIMES = {"image/png", "image/jpeg", "image/tiff", "image/webp"}
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@dataclass
class ScanResult:
    status: str  # clean|suspicious|infected|rejected
    detail: str


def _magic_ok(ext: str, data: bytes) -> bool:
    h = data[:16]
    if ext == "pdf":
        return data[:1024].find(b"%PDF-") != -1
    if ext == "png":
        return h.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return h.startswith(b"\xff\xd8\xff")
    if ext in ("tif", "tiff"):
        return h.startswith(b"II*\x00") or h.startswith(b"MM\x00*")
    if ext == "webp":
        return h[:4] == b"RIFF" and h[8:12] == b"WEBP"
    if ext in ("docx", "xlsx", "pptx"):
        if not h.startswith(b"PK\x03\x04"):
            return False
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            return False
        return "[Content_Types].xml" in names
    if ext in ("txt", "csv"):
        if b"\x00" in data[:4096]:
            return False
        try:
            data[:65536].decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False
    return False


def _clamav(data: bytes) -> ScanResult | None:
    if not settings.clamav_host:
        return None
    try:
        with socket.create_connection((settings.clamav_host, settings.clamav_port), timeout=30) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 65536):
                chunk = data[i:i + 65536]
                s.sendall(struct.pack(">I", len(chunk)) + chunk)
            s.sendall(struct.pack(">I", 0))
            resp = s.recv(4096).decode(errors="replace").strip("\0\n ")
    except OSError as e:
        return ScanResult("suspicious", f"تعذر الاتصال بخدمة فحص البرمجيات الضارة: {e}")
    if resp.endswith("OK"):
        return ScanResult("clean", "ClamAV: OK")
    return ScanResult("infected", f"ClamAV: {resp}")


def scan(ext: str, data: bytes) -> ScanResult:
    if EICAR in data:
        return ScanResult("infected", "EICAR test signature detected")
    if data[:2] == b"MZ" or data[:4] in (b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf") or data[:2] == b"#!":
        return ScanResult("rejected", "ملفات تنفيذية غير مسموح بها")
    if ext == "pdf":
        for marker in (rb"/JavaScript", rb"/JS\b", rb"/Launch", rb"/EmbeddedFile", rb"/RichMedia"):
            if re.search(marker, data):
                return ScanResult("suspicious", f"محتوى نشط داخل PDF ({marker.decode().strip(chr(92) + 'b')})")
    if ext in ("docx", "xlsx", "pptx"):
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            return ScanResult("rejected", "ملفات Office التي تحتوي على وحدات ماكرو غير مسموح بها")
    clam = _clamav(data)
    if clam is not None:
        return clam
    return ScanResult("clean", "built-in checks passed" + ("" if settings.clamav_host else " (ClamAV not configured)"))


def intake(db, filename: str, data: bytes, user_id: str | None) -> StoredFile:
    if not data:
        raise Validation("الملف فارغ")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise Validation(f"حجم الملف يتجاوز الحد المسموح ({settings.max_upload_mb} ميجابايت)")
    name = Path(filename or "file").name[:200]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED:
        raise Validation("نوع الملف غير مسموح به", {"allowed": sorted(ALLOWED)})
    if not _magic_ok(ext, data):
        raise Validation("محتوى الملف لا يطابق امتداده (تم رفض الملف)")
    res = scan(ext, data)
    if res.status != "clean":
        raise Validation(f"تم رفض الملف بعد الفحص الأمني: {res.detail}", {"scan_status": res.status})
    page_count = None
    mime = ALLOWED[ext]
    if mime == "application/pdf":
        try:
            with fitz.open(stream=data, filetype="pdf") as d:
                page_count = d.page_count
                if d.needs_pass:
                    raise Validation("ملفات PDF المحمية بكلمة مرور غير مدعومة")
        except (RuntimeError, ValueError, fitz.FileDataError):
            raise Validation("ملف PDF تالف أو غير صالح")
    elif mime in IMAGE_MIMES:
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.verify()
            with Image.open(io.BytesIO(data)) as im:
                page_count = getattr(im, "n_frames", 1)
        except Exception:
            raise Validation("ملف الصورة تالف أو غير صالح")
    key = random_token(24).replace("-", "x").replace("_", "y")
    blob, wrapped, kid = encrypt_blob(data)
    path = settings.storage_dir / key[:2] / f"{key}.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    sf = StoredFile(storage_key=key, original_name=name, mime=mime, size=len(data), sha256=sha256_hex(data),
                    wrapped_key=wrapped, key_id=kid, scan_status=res.status, scan_detail=res.detail,
                    page_count=page_count, created_by=user_id)
    db.add(sf)
    db.flush()
    return sf


def read(sf: StoredFile) -> bytes:
    if sf.shredded_at or not sf.wrapped_key:
        raise Validation("تم إتلاف هذا الملف وفق سياسة الاحتفاظ")
    path = settings.storage_dir / sf.storage_key[:2] / f"{sf.storage_key}.bin"
    return decrypt_blob(path.read_bytes(), sf.wrapped_key, sf.key_id)


def shred(sf: StoredFile) -> None:
    """Crypto-shred: drop the wrapped key and the ciphertext."""
    path = settings.storage_dir / sf.storage_key[:2] / f"{sf.storage_key}.bin"
    if path.exists():
        path.unlink()
    sf.wrapped_key = None
    sf.shredded_at = utcnow()


def extract_text(sf: StoredFile, data: bytes, max_pages: int = 300) -> str | None:
    if sf.mime == "application/pdf":
        try:
            with fitz.open(stream=data, filetype="pdf") as d:
                parts = [d[i].get_text("text") for i in range(min(d.page_count, max_pages))]
            text = "\n".join(parts).strip()
            return text or None
        except Exception:
            return None
    if sf.mime in ("text/plain", "text/csv"):
        return data.decode("utf-8", errors="replace")[:500_000]
    return None


# ------------------------------------------------------------- rendering ----
def _font(size: int):
    for cand in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(cand, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def page_image(sf: StoredFile, data: bytes, page_no: int, dpi: int = 110) -> Image.Image:
    if sf.mime == "application/pdf":
        with fitz.open(stream=data, filetype="pdf") as d:
            if page_no < 0 or page_no >= d.page_count:
                raise Validation("رقم الصفحة غير صالح")
            pix = d[page_no].get_pixmap(dpi=dpi, alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if sf.mime in IMAGE_MIMES:
        im = Image.open(io.BytesIO(data))
        if page_no:
            im.seek(page_no)
        im = im.convert("RGB")
        im.thumbnail((1800, 2400))
        return im
    raise Validation("المعاينة غير متاحة لهذا النوع من الملفات")


def apply_watermark(img: Image.Image, lines: list[str], strong: bool = True) -> Image.Image:
    w, h = img.size
    layer = Image.new("RGBA", (w * 2, h * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    fsize = max(14, w // 42)
    font = _font(fsize)
    text = "   |   ".join(lines)
    step_y = fsize * 5
    alpha = 46 if strong else 30
    for i, y in enumerate(range(0, h * 2, step_y)):
        d.text(((i % 2) * fsize * 6, y), (text + "      ") * 4, font=font, fill=(160, 20, 20, alpha))
    layer = layer.rotate(28, resample=Image.BICUBIC, center=(w, h))
    layer = layer.crop((w // 2, h // 2, w // 2 + w, h // 2 + h))
    out = Image.alpha_composite(img.convert("RGBA"), layer)
    # identity footer strip (always legible)
    d2 = ImageDraw.Draw(out)
    bar = max(18, fsize + 6)
    d2.rectangle([0, h - bar, w, h], fill=(255, 255, 255, 220))
    d2.text((8, h - bar + 3), " | ".join(lines), font=_font(max(11, fsize - 4)), fill=(120, 0, 0, 255))
    return out.convert("RGB")


def to_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def stamped_pdf(sf: StoredFile, data: bytes, lines: list[str]) -> bytes:
    """Return a PDF copy with a diagonal watermark and identity footer on every page."""
    text = "  |  ".join(lines)
    if sf.mime == "application/pdf":
        doc = fitz.open(stream=data, filetype="pdf")
    elif sf.mime in IMAGE_MIMES:
        doc = fitz.open()
        im = Image.open(io.BytesIO(data))
        for i in range(getattr(im, "n_frames", 1)):
            im.seek(i)
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=90)
            img_doc = fitz.open(stream=buf.getvalue(), filetype="jpeg")
            pdf_bytes = img_doc.convert_to_pdf()
            doc.insert_pdf(fitz.open("pdf", pdf_bytes))
    else:
        raise Validation("لا يمكن إنشاء نسخة مُعلَّمة لهذا النوع من الملفات")
    for page in doc:
        r = page.rect
        fs = max(9, r.width / 48)
        center = fitz.Point(r.width / 2, r.height / 2)
        for k in range(-3, 4):
            p = fitz.Point(r.width * 0.05, r.height / 2 + k * fs * 7)
            page.insert_text(p, text, fontsize=fs, color=(0.65, 0.1, 0.1), fill_opacity=0.22, stroke_opacity=0.22,
                             morph=(center, fitz.Matrix(-28)), overlay=True)
        page.insert_text(fitz.Point(12, r.height - 8), text, fontsize=max(7, fs * 0.7), color=(0.5, 0, 0), overlay=True)
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out
