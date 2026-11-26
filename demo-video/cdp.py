"""Tiny Chrome DevTools Protocol driver for filming the system headlessly (no Playwright needed)."""
import atexit
import base64
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

import websocket  # websocket-client

CHROME = next(p for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"] if os.path.exists(p))


class Browser:
    def __init__(self, profile: Path, width=1600, height=900, scale=2, port=9333):
        self.w, self.h, self.scale = width, height, scale
        profile.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
                                      f"--window-size={width},{height}", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                                      "--lang=ar", "--font-render-hinting=none", "--disable-features=Translate", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        atexit.register(self.proc.kill)  # never leave a headless Chrome holding the port after a failed run
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.25)
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], max_size=None, suppress_origin=True)
        self.i = 0
        self.events = []
        self.send("Page.enable"), self.send("Runtime.enable"), self.send("Animation.enable")
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale, mobile=False)

    def send(self, method, **params):
        self.i += 1
        my = self.i
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            self.events.append(msg)

    def js(self, expr, await_promise=True):
        r = self.send("Runtime.evaluate", expression=expr, awaitPromise=await_promise, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError("JS: " + json.dumps(r["exceptionDetails"])[:600])
        return r.get("result", {}).get("value")

    def goto(self, url, settle=1.2):
        self.send("Page.navigate", url=url)
        self.wait_idle(settle)

    def wait_idle(self, settle=1.0):
        t0 = time.time()
        while time.time() - t0 < 15:
            if self.js("document.readyState") == "complete":
                break
            time.sleep(0.1)
        time.sleep(settle)

    def wait_for(self, selector, timeout=15):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.js(f"!!document.querySelector({json.dumps(selector)})", await_promise=False):
                return True
            time.sleep(0.15)
        raise TimeoutError(selector)

    def wait_js(self, expr, timeout=20):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.js(expr, await_promise=False):
                return True
            time.sleep(0.15)
        raise TimeoutError(expr)

    def shot(self, path: Path, quality=92):
        r = self.send("Page.captureScreenshot", format="jpeg", quality=quality, captureBeyondViewport=False)
        path.write_bytes(base64.b64decode(r["data"]))

    def rect(self, selector):
        """CSS-pixel box of the first element matching selector (viewport coordinates)."""
        return self.js(f"""(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return null;
            const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }})()""")

    def rate(self, r):
        self.send("Animation.setPlaybackRate", playbackRate=r)

    def close(self):
        try:
            self.send("Browser.close")
        except Exception:
            pass
        self.proc.kill()
