"""Composes the demo film from the filmed shots: camera moves, cursor with click ripples, captions on frosted
pills, cross-fades, the scan effect, the letter close-up, title and end cards, then the music and interface
sounds.  python render.py [--preview]  ->  out/NACDW_EIMS_demo.mp4 (preview: half size, no audio)."""
import bisect
import json
import math
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy.io import wavfile

import sound
from timeline import TIMELINE, CAPTION_TRACK

HERE = Path(__file__).parent
WORK = HERE / "work"
SHOTS, OV, STILLS = WORK / "shots", WORK / "ov", WORK / "stills"
OUT = HERE / "out"
PREVIEW = "--preview" in sys.argv
W, H = (960, 540) if PREVIEW else (1920, 1080)
FPS = 30
VW, VH = 1600, 900
FF = imageio_ffmpeg.get_ffmpeg_exe()
K = W / 1920  # layout factor for overlays drawn here


def clamp(v, a, b):
    return max(a, min(b, v))


def smooth(k):
    k = clamp(k, 0.0, 1.0)
    return k * k * k * (k * (k * 6 - 15) + 10)  # smootherstep


# ------------------------------------------------------------------ shots
class Shot:
    def __init__(self, name):
        self.name = name
        m = json.loads((SHOTS / name / "manifest.json").read_text(encoding="utf-8"))
        self.m = m
        self.files = [SHOTS / name / f for f, _ in m["frames"]]
        self.starts = [t for _, t in m["frames"]]
        self.duration = m["duration"]
        self.scale = Image.open(self.files[0]).width / VW
        self.events = m["events"]
        self.marks = m["marks"]

    def frame(self, t):
        i = max(0, bisect.bisect_right(self.starts, t) - 1)
        return load(str(self.files[i]))

    def mark_t(self, key):
        return self.marks[key][4]

    def cursor(self, t):
        x, y = self.m["cursor0"]
        visible = False
        for e in self.events:
            if e["kind"] != "move":
                continue
            visible = True
            if t < e["t"]:
                break
            k = smooth((t - e["t"]) / e["dur"]) if e["dur"] else 1
            x, y = x + (e["x"] - x) * k, y + (e["y"] - y) * k
        return (x, y) if visible or any(e["kind"] == "click" for e in self.events) else None

    def clicks(self, t):
        return [(e["x"], e["y"], t - e["t"]) for e in self.events if e["kind"] == "click" and 0 <= t - e["t"] < 0.5]


@lru_cache(maxsize=4)
def load(path):
    return Image.open(path).convert("RGB")


SHOT_CACHE = {}


def shot(name):
    if name not in SHOT_CACHE:
        SHOT_CACHE[name] = Shot(name)
    return SHOT_CACHE[name]


# ------------------------------------------------------------------ camera
def resolve_target(sh, target, zoom):
    """target: 'full' | mark key | (x, y);  zoom: number or 'fit' (fit the mark with margin)"""
    if target == "full":
        return VW / 2, VH / 2, 1.0 if zoom in (None, "fit") else zoom
    if isinstance(target, (tuple, list)) and isinstance(target[0], str):
        key, fx, fy = target
        x, y, w, h, _ = sh.marks[key]
        return x + w * fx, y + h * fy, zoom
    if isinstance(target, str):
        x, y, w, h, _ = sh.marks[target]
        cx, cy = x + w / 2, y + h / 2
        if zoom == "fit" or zoom is None:
            zoom = clamp(min(VW / (w * 1.35), VH / (h * 1.6)), 1.0, 2.8)
        return cx, cy, zoom
    return target[0], target[1], zoom


CAM_CACHE = {}


def cam_at(sh, cam, t):
    """cam: [(t, target, zoom), ...] keyframes; moves ease between keyframes over their gap"""
    ck = (sh.name, id(cam))
    if ck not in CAM_CACHE:
        CAM_CACHE[ck] = [(resolve_time(sh, kt),) + resolve_target(sh, tg, z) for kt, tg, z in cam]
    keys = CAM_CACHE[ck]
    if t <= keys[0][0]:
        return keys[0][1:]
    for (t0, x0, y0, z0), (t1, x1, y1, z1) in zip(keys, keys[1:]):
        if t <= t1:
            k = smooth((t - t0) / max(1e-6, t1 - t0))
            return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, math.exp(math.log(z0) + (math.log(z1) - math.log(z0)) * k)
    return keys[-1][1:]


def resolve_time(sh, v):
    """numbers are shot seconds; '@mark±s' is relative to when a mark was taken; 'end-s' from the end"""
    if isinstance(v, (int, float)):
        return float(v)
    if v.startswith("@"):
        body = v[1:]
        for sign in ("+", "-"):
            if sign in body:
                key, off = body.split(sign, 1)
                return sh.mark_t(key) + (float(off) if sign == "+" else -float(off))
        return sh.mark_t(body)
    if v == "end":
        return sh.duration
    if v.startswith("end-"):
        return sh.duration - float(v[4:])
    raise ValueError(v)


def view(sh, cx, cy, z):
    vw, vh = VW / z, VH / z
    left = clamp(cx - vw / 2, 0, VW - vw)
    top = clamp(cy - vh / 2, 0, VH - vh)
    return left, top, vw, vh


def render_shot(seg, t):
    sh = shot(seg["shot"])
    st = seg["a"] + t
    cx, cy, z = cam_at(sh, seg["cam"], st)
    left, top, vw, vh = view(sh, cx, cy, z)
    s = sh.scale
    img = sh.frame(st).resize((W, H), Image.BICUBIC, box=(left * s, top * s, (left + vw) * s, (top + vh) * s), reducing_gap=None)
    f = W / vw
    to_out = lambda x, y: ((x - left) * f, (y - top) * f)
    if seg.get("cursor", True):
        draw_pointer(img, sh, st, to_out, z)
    if seg.get("fx") == "scan":
        draw_scan(img, sh, t, to_out, seg)
    return img


# ------------------------------------------------------------------ pointer
def make_cursor(h=40):
    sc = 4
    pts = [(0, 0), (0, 17.5), (4.4, 13.6), (7.4, 20.4), (10.0, 19.3), (7.1, 12.6), (12.6, 12.6)]
    u = h * sc / 21
    big = Image.new("RGBA", (int(16 * u) + 20, int(22 * u) + 20), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    poly = [(8 + x * u, 8 + y * u) for x, y in pts]
    shadow = Image.new("RGBA", big.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + 2.5 * sc, y + 3.5 * sc) for x, y in poly], fill=(0, 0, 0, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(3 * sc))
    d.polygon(poly, fill=(30, 36, 51, 255))
    inner = [(8 + x * u, 8 + y * u) for x, y in [(1.6, 3.6), (1.6, 14.0), (4.9, 11.1), (8.0, 17.9), (8.6, 17.6), (5.6, 11.0), (9.4, 11.0)]]
    d.polygon(inner, fill=(255, 255, 255, 255))
    out = Image.alpha_composite(shadow, big)
    return out.resize((out.width // sc, out.height // sc), Image.LANCZOS), (8 / sc, 8 / sc)


CURSOR, HOT = make_cursor(int(40 * K))


def draw_pointer(img, sh, t, to_out, z):
    p = sh.cursor(t)
    if p is None:
        return
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    pressed = 1.0
    for x, y, age in sh.clicks(t):
        ox, oy = to_out(x, y)
        k = age / 0.5
        r = (12 + 40 * smooth(k)) * K * (0.8 + 0.2 * z)
        a = int(150 * (1 - k) ** 1.4)
        d.ellipse((ox - r, oy - r, ox + r, oy + r), fill=(19, 165, 150, a // 3), outline=(15, 110, 100, a), width=max(1, int(3 * K)))
        if age < 0.14:
            pressed = 0.86
    ox, oy = to_out(*p)
    cur = CURSOR if pressed == 1.0 else CURSOR.resize((int(CURSOR.width * pressed), int(CURSOR.height * pressed)), Image.LANCZOS)
    ov.alpha_composite(cur, (int(ox - HOT[0] * pressed), int(oy - HOT[1] * pressed)))
    img.paste(ov, (0, 0), ov)


# ------------------------------------------------------------------ scan effect (over the QR on the cover)
def draw_scan(img, sh, t, to_out, seg):
    x, y, w, h, _ = sh.marks["qr"]
    (x0, y0), (x1, y1) = to_out(x, y), to_out(x + w, y + h)
    pad = 26 * K
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    appear = smooth(t / 0.35)
    L, th = 46 * K, max(2, int(6 * K))
    col = (19, 165, 150, int(255 * appear))
    for (cx, cy, sx, sy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
        d.line([(cx, cy + sy * L), (cx, cy), (cx + sx * L, cy)], fill=col, width=th, joint="curve")
    scan_t = seg.get("scan_from", 0.5)
    if scan_t <= t < scan_t + 1.4:
        k = (t - scan_t) / 1.4
        ly = y0 + (y1 - y0) * (0.5 - 0.5 * math.cos(2 * math.pi * k))
        for i in range(16):
            a = int(70 * (1 - i / 16) * appear)
            d.line([(x0 + 8, ly - i * 2.2 * K), (x1 - 8, ly - i * 2.2 * K)], fill=(19, 200, 180, a), width=max(1, int(2 * K)))
        d.line([(x0 + 4, ly), (x1 - 4, ly)], fill=(120, 255, 235, int(230 * appear)), width=max(2, int(4 * K)))
    done = seg.get("read_at", 2.0)
    if t >= done:
        k = smooth((t - done) / 0.4)
        d.rectangle((x0, y0, x1, y1), outline=(19, 165, 150, int(255 * k)), width=th)
        chip = scan_chip()
        cw, ch = chip.size
        cxp = int(x0 - cw - 34 * K)
        cyp = int((y0 + y1) / 2 - ch / 2 + (1 - k) * 24 * K)
        if cxp < 20:
            cxp = int(x1 + 34 * K)
        c = chip.copy()
        c.putalpha(c.getchannel("A").point(lambda v: int(v * k)))
        ov.alpha_composite(c, (cxp, max(10, cyp)))
    img.paste(ov, (0, 0), ov)


@lru_cache(maxsize=1)
def scan_chip():
    im = Image.open(OV / "scan_chip.png").convert("RGBA")
    im = im.crop(im.getchannel("A").getbbox())
    return im.resize((int(im.width * K), int(im.height * K)), Image.LANCZOS) if K != 1 else im


# ------------------------------------------------------------------ stills and cards
@lru_cache(maxsize=2)
def letter_layout():
    meta = json.loads((STILLS / "letter.json").read_text(encoding="utf-8"))
    page = Image.open(STILLS / "letter.png").convert("RGB")
    return page, meta


def render_letter(seg, t):
    """the page lying on a warm desk, the camera gliding from the whole page to the number at its head"""
    page, meta = letter_layout()
    pw, ph = page.size
    # world: page at its own pixels, with a margin of desk around it
    margin = 0.12 * ph
    world_w, world_h = pw + 2 * margin, ph + 2 * margin
    nx, ny, nw, nh = meta["number_box"] or [pw * 0.06, ph * 0.05, pw * 0.3, ph * 0.03]
    k = smooth((t - seg.get("push_from", 0.6)) / seg.get("push_dur", 2.6))
    # full page (height fits) -> close-up on the number
    z0_h = world_h
    z1_h = nh * 7.5
    vh = math.exp(math.log(z0_h) + (math.log(z1_h) - math.log(z0_h)) * k)
    vw = vh * W / H
    cx0, cy0 = world_w / 2, world_h / 2
    cx1, cy1 = margin + nx + nw / 2, margin + ny + nh / 2
    cx, cy = cx0 + (cx1 - cx0) * k, cy0 + (cy1 - cy0) * k
    left, top = cx - vw / 2, cy - vh / 2
    canvas = Image.new("RGB", (W, H), (234, 227, 213))
    f = W / vw
    # page placement in output space
    px0, py0 = (margin - left) * f, (margin - top) * f
    pw_o, ph_o = pw * f, ph * f
    # shadow
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rectangle((px0 + 10 * K, py0 + 16 * K, px0 + pw_o + 10 * K, py0 + ph_o + 16 * K), fill=(60, 50, 30, 80))
    sh = sh.filter(ImageFilter.GaussianBlur(22 * K))
    canvas.paste(sh, (0, 0), sh)
    # visible part of the page
    sx0, sy0 = max(0, (left - margin)), max(0, (top - margin))
    sx1, sy1 = min(pw, left - margin + vw), min(ph, top - margin + vh)
    if sx1 > sx0 and sy1 > sy0:
        part = page.resize((max(1, int((sx1 - sx0) * f)), max(1, int((sy1 - sy0) * f))), Image.BICUBIC, box=(sx0, sy0, sx1, sy1))
        canvas.paste(part, (int(round((sx0 + margin - left) * f)), int(round((sy0 + margin - top) * f))))
    # soft highlight around the number once close
    if k > 0.75:
        a = smooth((k - 0.75) / 0.25)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        bx0, by0 = (margin + nx - left) * f - 18 * K, (margin + ny - top) * f - 12 * K
        bx1, by1 = bx0 + nw * f + 36 * K, by0 + nh * f + 24 * K
        d.rounded_rectangle((bx0, by0, bx1, by1), radius=int(14 * K), outline=(232, 137, 43, int(230 * a)), width=max(2, int(5 * K)))
        canvas.paste(ov, (0, 0), ov)
    return canvas


@lru_cache(maxsize=16)
def layer(name):
    im = Image.open(OV / name).convert("RGBA")
    return im.resize((W, H), Image.LANCZOS) if im.size != (W, H) else im


def render_card(seg, t):
    base = layer("title_bg.png").convert("RGB")
    canvas = base.copy()
    for name, at, rise in seg["layers"]:
        k = smooth((t - at) / 0.9)
        if k <= 0:
            continue
        im = layer(name)
        if k < 1:
            im = im.copy()
            im.putalpha(im.getchannel("A").point(lambda v, k=k: int(v * k)))
        canvas.paste(im, (0, int((1 - k) * rise * K)), im)
    return canvas


# ------------------------------------------------------------------ captions
@lru_cache(maxsize=32)
def caption(key):
    im = layer(f"cap_{key}.png")
    a = im.getchannel("A")
    box = a.getbbox()
    return im, box, a.point(lambda v: 255 if v > 8 else 0)


def apply_caption(img, key, k, top=False):
    """frosted pill: blur what is behind, then the pill and its text, fading/rising by k"""
    im, box, mask = caption(key)
    dy = int((1 - k) * 18 * K) + (int(14 * K) - box[1] if top else 0)
    region = (box[0], box[1] + dy, box[2], box[3] + dy)
    behind = img.crop(region).filter(ImageFilter.GaussianBlur(int(16 * K) or 1))
    m = mask.crop(box).point(lambda v: int(v * k))
    img.paste(behind, region[:2], m)
    pill = im.crop(box)
    if k < 1:
        pill = pill.copy()
        pill.putalpha(pill.getchannel("A").point(lambda v: int(v * k)))
    img.paste(pill, region[:2], pill)


VIGNETTE = None


def vignette(img):
    global VIGNETTE
    if VIGNETTE is None:
        yy, xx = np.mgrid[0:H, 0:W]
        r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        VIGNETTE = (1 - 0.06 * np.clip((r - 0.45) / 0.95, 0, 1) ** 2.2)[..., None].astype(np.float32)
    return Image.fromarray((np.asarray(img, dtype=np.float32) * VIGNETTE).astype(np.uint8))


# ------------------------------------------------------------------ timeline
def layout():
    segs, t = [], 0.0
    for seg in TIMELINE:
        seg = dict(seg)
        if seg["kind"] == "shot":
            sh = shot(seg["shot"])
            seg["a"] = resolve_time(sh, seg.get("a", 0.0))
            seg["b"] = seg["a"] + seg["dur"] if "dur" in seg else resolve_time(sh, seg.get("b", "end"))
            seg["dur"] = seg["b"] - seg["a"]
        x = seg.get("xfade", 0.0) if segs else 0.0
        seg["start"] = t - x
        seg["xf"] = x
        t = seg["start"] + seg["dur"]
        segs.append(seg)
    return segs, t


def draw_seg(seg, t):
    kind = seg["kind"]
    if kind == "shot":
        return render_shot(seg, t)
    if kind == "letter":
        return render_letter(seg, t)
    if kind == "card":
        return render_card(seg, t)
    raise ValueError(kind)


def frame_at(segs, T):
    live = [s for s in segs if s["start"] <= T < s["start"] + s["dur"]]
    if not live:
        live = [segs[-1]]
    img = draw_seg(live[-1], T - live[-1]["start"])
    if len(live) > 1:
        prev, cur = live[-2], live[-1]
        k = smooth((T - cur["start"]) / max(1e-6, cur["xf"]))
        if k < 1:
            img = Image.blend(draw_seg(prev, T - prev["start"]), img, k)
    for a, b, key, top in CAPTION_TRACK_ABS:
        if a <= T < b:
            k = min(smooth((T - a) / 0.45), smooth((b - T) / 0.35))
            apply_caption(img, key, k, top)
    img = vignette(img)
    # fade from / to the card colour at the very start and end
    return img


CAPTION_TRACK_ABS = []


def main():
    global CAPTION_TRACK_ABS
    segs, total = layout()
    starts = {s["id"]: s for s in segs if "id" in s}

    def gt(ref):  # global time from ("seg_id", local_time)
        sid, lt = ref
        s = starts[sid]
        if isinstance(lt, str):
            lt = resolve_time(shot(s["shot"]), lt) - s["a"]
        return s["start"] + lt

    CAPTION_TRACK_ABS = [(gt(c[0]), gt(c[1]), c[2], len(c) > 3 and c[3] == "top") for c in CAPTION_TRACK]
    print(f"film length {total:.1f}s, {len(segs)} segments", flush=True)
    OUT.mkdir(exist_ok=True)
    video = OUT / ("preview.mp4" if PREVIEW else "video_only.mp4")
    cmd = [FF, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "medium" if not PREVIEW else "veryfast", "-crf", "17" if not PREVIEW else "24",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(total * FPS)
    for i in range(n):
        T = i / FPS
        img = frame_at(segs, T)
        p.stdin.write(img.tobytes())
        if i % 150 == 0:
            print(f"  frame {i}/{n}", flush=True)
    p.stdin.close()
    p.wait()
    if PREVIEW:
        print("preview:", video)
        return
    # ---- sound
    cues = {"groove": gt(("chooser", 0.0)), "outro": gt(("end", 0.0)) - 0.3,
            "lifts": [gt(("form_code", "@code+0.1")), gt(("scan", 2.0))]}
    music = sound.make_score(total, cues)
    fx = np.zeros(len(music), np.float32)

    def put(x, at, g=1.0):
        i = int(at * sound.SR)
        if 0 <= i < len(fx):
            x = x[: len(fx) - i]
            fx[i:i + len(x)] += x * g

    for s in segs:
        if s["kind"] != "shot":
            if s.get("xf", 0) > 0.3:
                put(sound.sfx("whoosh"), s["start"] - 0.2, 0.8)
            continue
        sh = shot(s["shot"])
        for e in sh.events:
            if not (s["a"] <= e["t"] < s["b"]):
                continue
            at = s["start"] + e["t"] - s["a"]
            if e["kind"] == "click":
                put(sound.sfx("click"), at, 0.9)
            elif e["kind"] == "key":
                for j in range(e.get("n", 1)):
                    put(sound.sfx("type"), at + j * 0.045, 0.8)
        if s.get("xf", 0) > 0.3:
            put(sound.sfx("whoosh"), s["start"] - 0.2, 0.55)
        if s.get("fx") == "scan":
            put(sound.sfx("scan"), s["start"] + s.get("scan_from", 0.5), 1.0)
    st = np.stack([fx, fx], 1)
    mix = music + st * 0.9
    mix = np.tanh(mix * 1.05) * 0.92
    wav = OUT / "soundtrack.wav"
    wavfile.write(wav, sound.SR, (mix * 32767).astype(np.int16))
    final = OUT / "NACDW_EIMS_demo.mp4"
    subprocess.run([FF, "-y", "-loglevel", "error", "-i", str(video), "-i", str(wav), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-shortest", "-movflags", "+faststart", str(final)], check=True)
    print("film:", final, f"{total:.1f}s")


if __name__ == "__main__":
    main()
