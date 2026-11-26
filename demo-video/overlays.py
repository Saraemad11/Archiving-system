"""Renders the film's text layers (captions, title and end cards, scan read-out) as transparent 1920x1080 PNGs
in headless Chrome, so Arabic is shaped and set by a real browser.  The logo is the system's own, used as-is."""
import base64
import json
import urllib.request
from pathlib import Path

from cdp import Browser

HERE = Path(__file__).parent
OV = HERE / "work" / "ov"
BRAND, ACCENT, INK = "#0F6E64", "#E8892B", "#1E2433"

CAPTIONS = {
    "login": ("الدخول", "دخول آمن: الجلسة محمية وتنتهي عند عدم النشاط، وكل عملية دخول مسجّلة"),
    "home": ("الرئيسية", "لوحة واحدة لكل ما ينتظرك: المطلوب منك، الاعتمادات، وأحدث المراسلات"),
    "nav": ("التنقل", "كل الأقسام ظاهرة في الشريط العلوي، و«جديد» يختصر الطريق إلى أي إجراء"),
    "chooser": ("صادر جديد", "اختر نوع المستند أولًا: خطاب خارجي، قرار داخلي، أو تقرير"),
    "form": ("صادر جديد", "نموذج الخطاب الخارجي: الموضوع أولًا، ثم بيانات الخطاب"),
    "registry": ("صادر جديد", "اختيار رمز المُصدِر والجهة المخاطَبة من السجل المعتمد"),
    "code": ("رقم الصادر", "الرقم يتكوّن تلقائيًا: رمز المُصدِر + التسلسل – رمز الجهة – التاريخ"),
    "body": ("صادر جديد", "ثم مضمون الخطاب… ويُولَّد على ترويسة التحالف الرسمية"),
    "issued": ("الإصدار", "المدير التنفيذي يُصدر مباشرة — وأي خطاب من غيره يذهب إليه للاعتماد أولًا"),
    "inside": ("داخل الخطاب", "رقم الصادر يُطبع داخل الخطاب نفسه، أعلى الترويسة"),
    "cover": ("الغلاف الخارجي", "الغلاف لا يُظهر رقم الصادر ولا رمز المُصدِر أو الجهة…"),
    "codes": ("الغلاف الخارجي", "…الرقم محفوظ فقط داخل رمز QR والباركود"),
    "scan": ("المسح", "مسح الرمز يقرأ رقم الصادر مباشرة"),
    "search": ("البحث", "والبحث بالرقم يفتح الخطاب فورًا في الأرشيف"),
    "approvals": ("الاعتماد", "صندوق اعتماد المدير التنفيذي: لا يخرج خطاب إلا بعد موافقته"),
    "approved": ("الاعتماد", "عند الموافقة يُمنح رقم الصادر تلقائيًا ويُطبع على الخطاب"),
    "org": ("المؤسسة", "الهيكل التنظيمي متفرّعًا بشكل هرمي — تكبير، سحب، وطيّ للفروع"),
    "reports": ("التقارير", "دفتر المراسلات بالأسبوع أو الشهر أو أي فترة، مع التصدير"),
    "english": ("اللغة", "الواجهة كاملة بالعربية والإنجليزية"),
}

BASE_CSS = f"""
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1920px; height: 1080px; background: transparent; overflow: hidden; direction: rtl; font-family: "Dubai", "Segoe UI", sans-serif; }}
.cap {{ position: absolute; left: 50%; bottom: 64px; transform: translateX(-50%); max-width: 1500px; padding: 20px 38px 22px; border-radius: 22px;
  background: rgba(10, 34, 31, .74); box-shadow: 0 18px 50px rgba(0,0,0,.28); border: 1px solid rgba(255,255,255,.10); text-align: center; white-space: nowrap; }}
.chip {{ display: inline-flex; align-items: center; gap: 10px; color: #F7C08A; font-weight: 700; font-size: 22px; letter-spacing: .3px; margin-bottom: 4px; }}
.chip i {{ width: 26px; height: 3px; border-radius: 2px; background: {ACCENT}; display: inline-block; }}
.txt {{ color: #fff; font-weight: 500; font-size: 38px; line-height: 1.45; }}
"""


def page(html, css=""):
    return f"<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'><style>{BASE_CSS}{css}</style></head><body>{html}</body></html>"


def render(b, html, out: Path, opaque=False):
    b.send("Emulation.setDefaultBackgroundColorOverride", **({} if opaque else {"color": {"r": 0, "g": 0, "b": 0, "a": 0}}))
    b.send("Page.navigate", url="data:text/html;base64," + base64.b64encode(html.encode("utf-8")).decode())
    b.wait_idle(0.25)
    b.js("document.fonts.ready.then(() => true)")
    r = b.send("Page.captureScreenshot", format="png")
    out.write_bytes(base64.b64decode(r["data"]))


def main(number="—"):
    OV.mkdir(parents=True, exist_ok=True)
    logo = OV / "logo.png"
    if not logo.exists():
        logo.write_bytes(urllib.request.urlopen("http://127.0.0.1:8030/api/v1/public/logo").read())
    logo_uri = "data:image/png;base64," + base64.b64encode(logo.read_bytes()).decode()
    b = Browser(HERE / "work" / "chrome-ov", width=1920, height=1080, scale=1, port=9334)
    for key, (chip, text) in CAPTIONS.items():
        render(b, page(f"<div class='cap'><div class='chip'><i></i>{chip}</div><div class='txt'>{text}</div></div>"), OV / f"cap_{key}.png")
    # title card, in layers so each part can arrive on its own
    bg_css = f"""body {{ background: radial-gradient(1200px 700px at 70% 30%, #FFFFFF 0%, #F6F1E7 55%, #EEE6D6 100%); }}
      .ln {{ position: absolute; inset: 0; background-image: linear-gradient(rgba(15,110,100,.05) 1px, transparent 1px); background-size: 100% 46px; }}"""
    render(b, page("<div class='ln'></div>", bg_css), OV / "title_bg.png", opaque=True)
    render(b, page(f"<img src='{logo_uri}' style='position:absolute; left:50%; top:250px; transform:translateX(-50%); height:210px;'>"), OV / "title_logo.png")
    render(b, page(f"""<div style='position:absolute; inset:520px 0 auto; text-align:center; color:{INK}; font-weight:700; font-size:66px;'>
      منظومة الإدارة المؤسسية والأرشفة الإلكترونية</div>"""), OV / "title_name.png")
    render(b, page(f"""<div style='position:absolute; inset:628px 0 auto; text-align:center;'>
      <span style='display:inline-block; width:70px; height:4px; background:{ACCENT}; border-radius:2px; vertical-align:middle; margin:0 18px;'></span>
      <span style='color:{BRAND}; font-weight:500; font-size:40px; vertical-align:middle;'>جولة في تجربة الاستخدام</span>
      <span style='display:inline-block; width:70px; height:4px; background:{ACCENT}; border-radius:2px; vertical-align:middle; margin:0 18px;'></span></div>"""), OV / "title_sub.png")
    render(b, page("""<div style='position:absolute; inset:auto 0 70px; text-align:center; color:#7B8091; font-size:24px;'>
      البيانات الظاهرة في هذا العرض بيانات تجريبية</div>"""), OV / "title_note.png")
    # end card
    render(b, page(f"<img src='{logo_uri}' style='position:absolute; left:50%; top:220px; transform:translateX(-50%); height:230px;'>"), OV / "end_logo.png")
    render(b, page(f"""<div style='position:absolute; inset:520px 0 auto; text-align:center; color:{INK}; font-weight:700; font-size:58px;'>
      كل مستند في مكانه، وكل إجراء له مسؤول</div>"""), OV / "end_line.png")
    render(b, page(f"""<div style='position:absolute; inset:620px 0 auto; text-align:center; color:{BRAND}; font-weight:500; font-size:34px;'>
      منظومة الإدارة المؤسسية والأرشفة الإلكترونية</div>"""), OV / "end_sub.png")
    # scan read-out chip (placed next to the code by the renderer, so it is drawn at the top-left of its canvas)
    render(b, page(f"""<div style='position:absolute; right:0; top:0; padding:22px 40px 24px; border-radius:22px; background:#fff; box-shadow:0 20px 50px rgba(10,30,30,.25);
      border:2px solid {BRAND}; text-align:right;'>
      <div style='color:{BRAND}; font-weight:700; font-size:30px;'>✓ تمت قراءة الرمز</div>
      <div style='direction:ltr; unicode-bidi:plaintext; text-align:right; color:{INK}; font-weight:700; font-size:68px; letter-spacing:1px;'>{number}</div></div>""",
                   "body { width: 1920px; height: 1080px; } div[style*='absolute'] { right: 1300px !important; top: 20px !important; }"), OV / "scan_chip.png")
    b.close()
    print("overlays ready")


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "—")
