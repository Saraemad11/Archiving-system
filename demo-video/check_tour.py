"""Checks the in-app tour on the demo copy: user menu → «جولة تعريفية بالنظام» → the film loads and plays."""
import json
import os
import shutil
import time
from pathlib import Path

from cdp import Browser

HERE = Path(__file__).parent
inst = Path(os.environ["EIMS_DEMO_INSTANCE"])
creds = json.loads((inst / "VIDEO_CREDENTIALS.json").read_text(encoding="utf-8"))
shutil.rmtree(HERE / "work" / "chrome-tour", ignore_errors=True)
b = Browser(HERE / "work" / "chrome-tour", scale=1, port=9335)
print("browser up", flush=True)
b.goto("http://127.0.0.1:8030/", settle=1.0)
print("login:", b.js(f"""fetch('/api/v1/auth/login', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
  body: JSON.stringify({{username: 'superadmin', password: {json.dumps(creds['superadmin'])}}})}}).then(r => r.status)"""), flush=True)
b.send("Page.reload")
b.wait_for(".user-chip", timeout=25)
time.sleep(1.0)
b.js("document.querySelector('.user-chip').click()", await_promise=False)
time.sleep(0.6)
print("menu:", b.js("[...document.querySelectorAll('.pop .mi, .pop a')].map(e => e.textContent.trim())", await_promise=False), flush=True)
b.js("[...document.querySelectorAll('.pop .mi')].find(e => e.textContent.includes('جولة')).click()", await_promise=False)
time.sleep(5)
print("player:", b.js("""(() => { const v = document.querySelector('.modal video'); return v ? {ready: v.readyState, err: v.error && v.error.code,
  dur: Math.round(v.duration), t: +v.currentTime.toFixed(1), w: v.videoWidth, paused: v.paused, title: document.querySelector('.modal h2').textContent} : null; })()""",
                     await_promise=False), flush=True)
b.shot(HERE / "work" / "tour_modal.jpg", quality=80)
b.proc.kill()
print("done", flush=True)
