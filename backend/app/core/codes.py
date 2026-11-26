"""QR (verification URL only) and Code 128-B barcode rendered as SVG."""
from __future__ import annotations

from xml.sax.saxutils import escape

import qrcode
from qrcode.constants import ERROR_CORRECT_M

from ..config import settings


def verify_url(verify_ref: str) -> str:
    # The QR carries only a public verification address with an opaque reference:
    # no token, no document id, no direct file link.
    return f"{settings.public_base_url}/verify/{verify_ref}"


def qr_svg(data: str, size: int = 160, color: str = "#0E2F2B") -> str:
    q = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=2, box_size=1)
    q.add_data(data)
    q.make(fit=True)
    m = q.get_matrix()
    n = len(m)
    path = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                path.append(f"M{start} {y}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{size}" height="{size}" '
            f'shape-rendering="crispEdges" role="img" aria-label="QR"><rect width="{n}" height="{n}" fill="#fff"/>'
            f'<path d="{"".join(path)}" fill="{color}"/></svg>')


_C128 = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
    "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
    "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
    "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
    "231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
    "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
    "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
    "114131", "311141", "411131", "211412", "211214", "211232", "2331112",
]


def code128_svg(value: str, height: int = 48, module: float = 1.6, color: str = "#0E2F2B", show_text: bool = True) -> str:
    if not value or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise ValueError("Code128-B supports printable ASCII only")
    codes = [104] + [ord(c) - 32 for c in value]
    check = (104 + sum((i + 1) * v for i, v in enumerate(codes[1:]))) % 103
    codes += [check, 106]
    widths = "".join(_C128[c] for c in codes)
    quiet = 10
    total = quiet * 2 + sum(int(w) for w in widths)
    x = quiet
    rects = []
    for i, w in enumerate(widths):
        w = int(w)
        if i % 2 == 0:
            rects.append(f'<rect x="{x * module:.2f}" y="0" width="{w * module:.2f}" height="{height}"/>')
        x += w
    text_h = 16 if show_text else 0
    width = total * module
    txt = (f'<text x="{width / 2:.1f}" y="{height + 13}" font-family="monospace" font-size="12" text-anchor="middle" '
           f'fill="{color}">{escape(value)}</text>') if show_text else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.2f} {height + text_h}" width="{width:.0f}" '
            f'height="{height + text_h}" role="img" aria-label="barcode {escape(value)}"><rect width="100%" height="100%" fill="#fff"/>'
            f'<g fill="{color}">{"".join(rects)}</g>{txt}</svg>')
