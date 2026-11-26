"""Generate documents from the official templates (as in the previous archive system's «إنشاء مستند من قالب»):

    external_letter   خطاب خارجي  — issuer code, addressed entity, addressee, greeting, reference, cooperation, request, signatory
    internal_decision قرار داخلي  — decision no./year, extra legal bases, articles (the closing article is fixed), signatory
    report            تقرير        — internal/external, «أولاً: عام», «ثانياً: التفصيلات», «ثالثاً: الإجراءات أو المخرجات»

The PDF carries the alliance letterhead (logo), and for outgoing letters the outgoing code (e.g. ب99-هـ50-260908) and date.
A letter generated before approval shows «يُمنح عند الإصدار»; it is re-rendered with the code when it is issued.
"""
from __future__ import annotations

import html
from datetime import date
from pathlib import Path

import pymupdf

from ..config import settings

TEMPLATES = {
    "external_letter": {"name": "خطاب خارجي", "doc_type": "outgoing_letter"},
    "internal_decision": {"name": "قرار داخلي", "doc_type": "decision"},
    "report": {"name": "تقرير", "doc_type": "report"},
}
FIXED_LAST_ARTICLE = "على جميع الجهات المختصة تنفيذ هذا القرار كل فيما يخصه."
BRAND = (0x10 / 255, 0x6B / 255, 0x62 / 255)
ACCENT = (0xF2 / 255, 0x8C / 255, 0x28 / 255)
A4 = (595, 842)
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def _e(v) -> str:
    return html.escape(str(v or "").strip())


def _fonts():
    """Arial (Windows) gives real bold; otherwise MuPDF's built-in Noto fonts (Arabic shaping in both)."""
    for d in (Path(r"C:\Windows\Fonts"), Path("/usr/share/fonts/truetype/msttcorefonts")):
        if (d / "arial.ttf").exists() and (d / "arialbd.ttf").exists():
            css = ("@font-face {font-family: ar; src: url(arial.ttf);} @font-face {font-family: arb; src: url(arialbd.ttf);} "
                   "body, div, p {font-family: ar;} b, .b {font-family: arb; font-weight: normal;}")
            return pymupdf.Archive(str(d)), css
    return None, "b, .b {font-weight: bold;}"


BASE_CSS = """
body { direction: rtl; text-align: right; font-size: 13pt; line-height: 1.75; color: #111; }
p { margin: 0 0 8pt 0; text-align: justify; }
.c { text-align: center; }
.to { margin-bottom: 10pt; }
.greet { text-align: center; margin: 6pt 0 10pt 0; }
.title { text-align: center; font-size: 15pt; margin: 4pt 0 10pt 0; }
.h { margin-top: 8pt; }
.sign { margin-top: 26pt; margin-right: 300pt; text-align: center; }
ul { margin: 0 20pt 0 0; padding: 0; }
li { margin-bottom: 4pt; }
"""


def _date_ar(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}م"


def _logo_bytes(db) -> bytes | None:
    try:
        from ..api.settings_api import get_setting
        from ..core import files as fstore
        from ..models import StoredFile
        fid = get_setting(db, "logo_file_id")
        sf = db.get(StoredFile, fid) if fid else None
        if sf and not sf.shredded_at:
            return fstore.read(sf)
    except Exception:
        pass
    p = settings.instance_dir.parent / "branding" / "nacdw-logo.png"
    return p.read_bytes() if p.exists() else None


def body_html(key: str, f: dict, *, entity_name: str | None = None) -> str:
    if key == "external_letter":
        to = []
        if f.get("recipient_name"):
            to.append(f"<b>معالي السيد/ {_e(f['recipient_name'])}</b>")
        if f.get("recipient_title"):
            to.append(f"<b>{_e(f['recipient_title'])}</b>")
        if entity_name and entity_name not in (f.get("recipient_title") or ""):
            to.append(f"<b>{_e(entity_name)}</b>")
        parts = [f'<div class="to">{"<br>".join(to)}</div>' if to else "", '<div class="greet b">تحية طيبة وبعد،،،</div>']
        if f.get("greeting_reason"):
            parts.append(f"<p>نظرًا لـ{_e(f['greeting_reason'])}، نتقدم لسيادتكم بخالص التحية والتقدير.</p>")
        p2 = []
        if f.get("reference_text"):
            p2.append(f"وبالإشارة إلى {_e(f['reference_text'])}،")
        if f.get("cooperation_context"):
            p2.append(f"وفي إطار التعاون المشترك {_e(f['cooperation_context'])}،")
        p2.append(f"نرجو التكرم بـ{_e(f.get('request_body'))}.")
        parts.append(f"<p>{' '.join(p2)}</p>")
        parts.append('<div class="greet">وتفضلوا بقبول فائق الاحترام والتقدير،،،</div>')
        sig = [x for x in (f.get("sender_title"), f.get("sender_name")) if x]
        if sig:
            parts.append(f'<div class="sign"><b>{_e(sig[0])}</b>' + (f"<br>{_e(sig[1])}" if len(sig) > 1 else "") + "</div>")
        return "".join(parts)
    if key == "internal_decision":
        year = f.get("decision_year") or date.today().year
        parts = [f'<div class="title b">قرار رقم ({_e(f.get("decision_no"))}) لسنة {_e(year)}</div>']
        if f.get("title"):
            parts.append(f'<div class="c b">بشأن: {_e(f["title"])}</div><br>')
        if f.get("signer_title"):
            parts.append(f"<p>إن {_e(f['signer_title'])}،</p>")
        bases = [b for b in (f.get("extra_legal_basis") or []) if str(b).strip()]
        if bases:
            parts.append("<p>بعد الاطلاع على:</p>" + "".join(f'<p style="margin-right:18pt">{i}- {_e(b)}؛</p>' for i, b in enumerate(bases, 1)))
        parts.append('<div class="title b">قرر</div>')
        arts = [a for a in (f.get("article1_text"), f.get("article2_text")) if a and str(a).strip()] + [FIXED_LAST_ARTICLE]
        ordinal = ["الأولى", "الثانية", "الثالثة", "الرابعة"]
        for i, a in enumerate(arts):
            parts.append(f'<p><b>المادة {ordinal[i]}:</b> {_e(a)}</p>')
        sig = [x for x in (f.get("signer_title"), f.get("signer_name")) if x]
        if sig:
            parts.append(f'<div class="sign"><b>{_e(sig[0])}</b>' + (f"<br>{_e(sig[1])}" if len(sig) > 1 else "") + "</div>")
        return "".join(parts)
    if key == "report":
        kind = "تقرير خارجي" if f.get("report_kind") == "external" else "تقرير داخلي"
        parts = [f'<div class="title b">{kind}</div>']
        if f.get("title"):
            parts.append(f'<div class="c b">بشأن: {_e(f["title"])}</div><br>')
        parts.append(f'<p class="h"><b>أولاً: عام</b></p><p>{_e(f.get("section1_text"))}</p>')
        parts.append(f'<p class="h"><b>ثانياً: التفصيلات</b></p><p>{_e(f.get("section2_text"))}</p>')
        pts = [x for x in (f.get("section3_points") or []) if str(x).strip()]
        if pts:
            parts.append('<p class="h"><b>ثالثاً: الإجراءات أو المخرجات</b></p>' + "".join(f'<p style="margin-right:18pt">{i}- {_e(x)}</p>' for i, x in enumerate(pts, 1)))
        return "".join(parts)
    raise ValueError("قالب غير معروف")


def render(db, key: str, fields: dict, *, on: date, code: str | None = None, entity_name: str | None = None,
           org_name: str = "التحالف الوطني للعمل الأهلي التنموي") -> bytes:
    arch, font_css = _fonts()
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    W, H = A4
    # header: logo at the top right (RTL), brand band, reference block at the top left
    logo = _logo_bytes(db)
    if logo:
        try:
            page.insert_image(pymupdf.Rect(W - 40 - 190, 28, W - 40, 28 + 78), stream=logo, keep_proportion=True)
        except Exception:
            logo = None
    if not logo:
        page.insert_htmlbox(pymupdf.Rect(W - 300, 40, W - 40, 100), f'<div class="b" style="font-size:14pt">{_e(org_name)}</div>',
                            css=BASE_CSS + font_css, archive=arch)
    page.draw_rect(pymupdf.Rect(40, 114, W - 40, 117), color=None, fill=BRAND)
    page.draw_rect(pymupdf.Rect(40, 117, 200, 119), color=None, fill=ACCENT)
    ref = []
    if key == "external_letter":
        ref.append(f'<b>صادر:</b> {_e(code) if code else "يُمنح عند الإصدار"}')
    ref.append(f"<b>التاريخ:</b> {_date_ar(on)}")
    page.insert_htmlbox(pymupdf.Rect(40, 40, 300, 108), '<div style="font-size:10.5pt; line-height:1.6">' + "<br>".join(ref) + "</div>",
                        css=BASE_CSS + font_css, archive=arch)
    # body
    page.insert_htmlbox(pymupdf.Rect(55, 138, W - 55, H - 86), "<body>" + body_html(key, fields, entity_name=entity_name) + "</body>",
                        css=BASE_CSS + font_css, archive=arch, scale_low=0.55)
    # footer
    page.draw_line(pymupdf.Point(40, H - 64), pymupdf.Point(W - 40, H - 64), color=BRAND, width=0.8)
    page.insert_htmlbox(pymupdf.Rect(40, H - 60, W - 40, H - 30), f'<div class="c" style="font-size:9pt; color:#444">{_e(org_name)}</div>',
                        css=BASE_CSS + font_css, archive=arch)
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out
