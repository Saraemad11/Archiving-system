"""Frame-exact filming of the system in headless Chrome.

The page runs on a virtual clock: timers, requestAnimationFrame, performance.now and every CSS animation /
transition are stepped by this script, so each captured frame is exactly 1/fps later than the previous one in
the page's own time — UI motion comes out smooth even though one 3200x1800 capture takes ~2 s of real time.
Network calls stay real; every step waits for them to finish.

Each shot is written to work/shots/<name>/ as numbered JPEGs + manifest.json:
  frames  [[file, start_time_s], ...]       film time at which each frame appears
  events  [{t, kind: move|click, x, y, dur}] cursor (drawn later, CSS px of a 1600x900 viewport)
  marks   {key: [x, y, w, h, t]}             element boxes for the camera and highlights
"""
import json
import time
from pathlib import Path

from cdp import Browser

HERE = Path(__file__).parent
SHOTS = HERE / "work" / "shots"

VT_JS = r"""
(() => {
  if (window.__vt) return; window.__vt = true;
  const realST = window.setTimeout.bind(window);
  let V = 0, seq = 1e6; const q = new Map(), rafs = new Map();
  window.setTimeout = (fn, d = 0, ...args) => { const id = ++seq; d = +d || 0; q.set(id, { due: V + d, fn, args });
    if (d <= 0) realST(() => window.__vrun(), 0); return id; };
  window.clearTimeout = id => { q.delete(id); };
  window.setInterval = (fn, d = 0, ...args) => { const id = ++seq; d = Math.max(+d || 0, 1); q.set(id, { due: V + d, fn, args, every: d }); return id; };
  window.clearInterval = id => { q.delete(id); };
  window.requestAnimationFrame = fn => { const id = ++seq; rafs.set(id, fn); return id; };
  window.cancelAnimationFrame = id => { rafs.delete(id); };
  performance.now = () => V;
  window.__vrun = () => {
    for (let guard = 0; guard < 2000; guard++) {
      let best = null; for (const e of q) if (e[1].due <= V && (!best || e[1].due < best[1].due)) best = e;
      if (!best) break;
      const [id, t] = best; if (t.every) t.due += t.every; else q.delete(id);
      try { typeof t.fn === "function" ? t.fn(...t.args) : 0; } catch (e) { console.error(e); }
    }
  };
  const born = new WeakMap();
  const anims = () => {
    for (const a of document.getAnimations()) {
      if (!born.has(a)) born.set(a, V);
      const lt = V - born.get(a), end = a.effect && a.effect.getComputedTiming().endTime;
      try { if (isFinite(end) && lt >= end) a.finish(); else { a.pause(); a.currentTime = lt; } } catch (e) { /* ignore */ }
    }
  };
  window.__vstep = to => {
    while (V < to) {
      V = Math.min(to, V + 16); window.__vrun();
      const fs = [...rafs.values()]; rafs.clear(); fs.forEach(f => { try { f(V); } catch (e) { console.error(e); } });
    }
    window.__vrun(); anims(); return V;
  };
  const rf = window.fetch.bind(window); window.__pending = 0;
  window.fetch = (...a) => { window.__pending++; return rf(...a).finally(() => { window.__pending--; }); };
  // helpers used by the film script
  window.__el = (sel, text) => { const all = [...document.querySelectorAll(sel)].filter(e => e.offsetParent !== null || e.getClientRects().length);
    return text ? all.find(e => e.textContent.replace(/\s+/g, " ").includes(text)) : all[0]; };
  window.__box = (sel, text) => { const e = window.__el(sel, text); if (!e) return null; const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; };
  // a drawn dropdown standing in for the native one (headless Chrome does not paint native popups)
  window.__openSelect = sel => {
    const s = document.querySelector(sel), r = s.getBoundingClientRect(); s.focus();
    const box = document.createElement("div"); box.className = "__fsel";
    Object.assign(box.style, { position: "fixed", left: r.left + "px", top: (r.bottom + 6) + "px", width: r.width + "px", background: "var(--surface)",
      border: "1px solid var(--line)", borderRadius: "12px", boxShadow: "0 18px 44px rgba(20,30,40,.20)", zIndex: 9999, padding: "6px", direction: "rtl",
      animation: "pop .18s ease-out both", transformOrigin: "top center", maxHeight: "420px", overflow: "hidden" });
    const row = (o, sub) => { const d = document.createElement("div"); d.className = "__fopt"; d.dataset.v = o.value; d.textContent = o.textContent;
      Object.assign(d.style, { padding: "9px 14px", borderRadius: "8px", fontSize: "14.5px", color: "var(--ink)", paddingInlineStart: sub ? "22px" : "14px" }); return d; };
    for (const n of s.children) {
      if (n.tagName === "OPTGROUP") { const g = document.createElement("div"); g.textContent = n.label;
        Object.assign(g.style, { padding: "8px 12px 4px", fontSize: "12px", fontWeight: "800", color: "var(--muted)" }); box.append(g);
        for (const o of n.children) box.append(row(o, true)); }
      else if (n.value) box.append(row(n, false));
    }
    document.body.append(box);
    return [...box.querySelectorAll(".__fopt")].map(o => { const b = o.getBoundingClientRect(); return { v: o.dataset.v, text: o.textContent, box: [b.left, b.top, b.width, b.height] }; });
  };
  window.__hoverOpt = v => document.querySelectorAll(".__fopt").forEach(o => { const on = o.dataset.v === v;
    o.style.background = on ? "color-mix(in srgb, var(--brand) 11%, transparent)" : ""; o.style.color = on ? "var(--brand)" : "var(--ink)"; o.style.fontWeight = on ? "700" : ""; });
  window.__pick = (sel, v) => { const b = document.querySelector(".__fsel"); if (b) b.remove(); const s = document.querySelector(sel);
    s.value = v; s.dispatchEvent(new Event("input", { bubbles: true })); s.dispatchEvent(new Event("change", { bubbles: true })); };
})();
"""


class Film:
    def __init__(self, profile="chrome-film", scale=2, fps=24):
        self.b = Browser(HERE / "work" / profile, scale=scale)
        self.b.send("Page.addScriptToEvaluateOnNewDocument", source=VT_JS)
        self.fps, self.V, self.s = fps, 0.0, None
        self.mouse = (800, 450)
        self.ncap = 0
        self.t0 = time.time()

    # ---- shots
    def start(self, name):
        self.end()
        d = SHOTS / name
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*"):
            f.unlink()
        self.s = {"name": name, "dir": d, "t": 0.0, "frames": [], "events": [], "marks": {}, "cursor0": list(self.mouse)}
        print(f"[{time.time() - self.t0:6.0f}s] shot {name}", flush=True)

    def end(self):
        if not self.s:
            return
        s = self.s
        (s["dir"] / "manifest.json").write_text(json.dumps({k: s[k] for k in ("name", "frames", "events", "marks", "cursor0")} | {"duration": round(s["t"], 4)},
                                                           ensure_ascii=False, indent=1), encoding="utf-8")
        self.s = None

    # ---- clock and capture
    def js(self, expr):
        return self.b.js(expr, await_promise=False)

    def settle(self):
        for _ in range(200):
            if not self.js("window.__pending || 0"):
                break
            time.sleep(0.05)
        time.sleep(0.05)

    def step(self, ms=0.0):
        self.V += ms
        self.js(f"__vstep({self.V:.2f})")
        self.settle()
        self.js(f"__vstep({self.V:.2f})")

    def cap(self, dur):
        s = self.s
        f = s["dir"] / f"f{len(s['frames']):04d}.jpg"
        self.b.shot(f)
        self.ncap += 1
        s["frames"].append([f.name, round(s["t"], 4)])
        s["t"] += dur

    def hold(self, sec):
        """one frame on screen for `sec` of film; the page clock moves on with it"""
        self.step(0)
        self.cap(sec)
        self.step(sec * 1000)

    def play(self, sec, fps=None):
        """film motion frame by frame"""
        fps = fps or self.fps
        self.step(0)
        for _ in range(max(1, round(sec * fps))):
            self.cap(1 / fps)
            self.step(1000 / fps)

    def wait(self, sec):
        """let page time pass without filming (settles transitions before a cut)"""
        self.step(sec * 1000)

    # ---- marks and pointer
    def box(self, sel, text=None):
        return self.js(f"__box({json.dumps(sel)}, {json.dumps(text)})")

    def mark(self, key, sel, text=None):
        r = self.box(sel, text)
        if r:
            self.s["marks"][key] = [round(v, 1) for v in r] + [round(self.s["t"], 3)]
        return r

    def xy(self, target, text=None, at=(0.5, 0.5)):
        if isinstance(target, (tuple, list)) and len(target) == 2:
            return target
        r = self.box(target, text) if isinstance(target, str) else target
        if not r:
            raise RuntimeError(f"not found: {target} {text or ''}")
        return (r[0] + r[2] * at[0], r[1] + r[3] * at[1])

    def move(self, target, text=None, dur=0.55, motion=False, at=(0.5, 0.5)):
        x, y = self.xy(target, text, at)
        self.s["events"].append({"t": round(self.s["t"], 4), "kind": "move", "x": round(x, 1), "y": round(y, 1), "dur": dur})
        self.b.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        self.mouse = (x, y)
        (self.play if motion else self.hold)(dur)
        return x, y

    def click(self, target, text=None, dur=0.55, motion=False, at=(0.5, 0.5), real=True):
        x, y = self.move(target, text, dur, motion, at)
        self.s["events"].append({"t": round(self.s["t"], 4), "kind": "click", "x": round(x, 1), "y": round(y, 1)})
        if real:
            for typ in ("mousePressed", "mouseReleased"):
                self.b.send("Input.dispatchMouseEvent", type=typ, x=x, y=y, button="left", clickCount=1)
        return x, y

    def type(self, text, cps=16, chunk=1):
        for i in range(0, len(text), chunk):
            self.s["events"].append({"t": round(self.s["t"], 4), "kind": "key", "n": len(text[i:i + chunk])})
            self.b.send("Input.insertText", text=text[i:i + chunk])
            self.step(0)
            self.cap(chunk / cps)
            self.step(1000 * chunk / cps)

    def scroll_to(self, y, sec=1.0, film=True):
        y0 = self.js("window.scrollY")
        n = max(1, round(sec * self.fps)) if film else 1
        for i in range(1, n + 1):
            k = i / n
            e = k * k * (3 - 2 * k)  # smoothstep
            self.js(f"window.scrollTo({{top: {y0 + (y - y0) * e:.1f}, behavior: 'instant'}})")
            if film:
                self.step(0)
                self.cap(1 / self.fps)
                self.step(1000 / self.fps)
        if not film:
            self.step(0)

    def pick(self, select_sel, option_text, dur=0.5):
        """open the (drawn) dropdown, glide to the option, choose it"""
        self.click(select_sel, real=False, dur=dur)
        opts = self.js(f"__openSelect({json.dumps(select_sel)})")
        self.play(0.25)
        self.hold(0.35)
        opt = next(o for o in opts if option_text in o["text"])
        self.s["marks"]["dropdown"] = [round(v, 1) for v in self._union([o["box"] for o in opts])] + [round(self.s["t"], 3)]
        self.move(opt["box"], dur=0.5, at=(0.75, 0.5))
        self.js(f"__hoverOpt({json.dumps(opt['v'])})")
        self.hold(0.35)
        x, y = self.mouse
        self.s["events"].append({"t": round(self.s["t"], 4), "kind": "click", "x": round(x, 1), "y": round(y, 1)})
        self.js(f"__pick({json.dumps(select_sel)}, {json.dumps(opt['v'])})")
        self.step(0)

    @staticmethod
    def _union(boxes):
        x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
        return [x0, y0, x1 - x0, y1 - y0]

    def goto(self, url):
        self.b.send("Page.navigate", url=url)
        time.sleep(0.4)
        self.b.wait_idle(0.3)

    def close(self):
        self.end()
        self.b.close()
        print(f"captures: {self.ncap}, {time.time() - self.t0:.0f}s", flush=True)
