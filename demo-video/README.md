# Demo film — منظومة الإدارة المؤسسية والأرشفة الإلكترونية

A cinematic walkthrough of the system, filmed from the real application (not mock-ups), with Arabic
captions and an original synthesised music bed. Output: `out/NACDW_EIMS_demo.mp4` (1920×1080, 30 fps).

## Safety

Filming never touches the real instance. `demo_instance.py setup` copies `instance/` (SQLite backup API,
storage, dev key) into a scratch folder, gives the three filmed accounts one-off passwords
(`VIDEO_CREDENTIALS.json` inside the copy, never printed) and hides the demo banner **in the copy only**.
Outgoing numbers issued and approvals given while filming are consumed in the copy.

## Pipeline (Windows, from this folder)

```powershell
$env:EIMS_DEMO_INSTANCE = "$env:TEMP\eims-demo-instance"   # any scratch folder
..\.venv\Scripts\python.exe demo_instance.py setup          # fresh copy of instance/
..\.venv\Scripts\python.exe demo_instance.py serve          # keep running: http://127.0.0.1:8030
..\.venv\Scripts\python.exe prep_copy.py                    # readable test texts + a pending employee letter
python shoot.py                                             # films every scene (~30 min at 2x)
..\.venv\Scripts\python.exe export_letter.py "دعوة لحضور الاجتماع التنسيقي لمؤسسات التحالف"
python overlays.py "<issued number>"                        # captions, title/end cards, scan read-out
python render.py --preview                                  # half-size check, no audio
python render.py                                            # final film + soundtrack
```

`python` = a Python with numpy, scipy, Pillow, websocket-client and imageio-ffmpeg (the system Python 3.10
here); the project venv is only needed where the backend is imported.

## Files

| file | role |
|---|---|
| `cdp.py` | minimal Chrome DevTools driver (headless Chrome/Edge, no Playwright) |
| `film.py` | frame-exact filming: the page runs on a virtual clock (timers, rAF, CSS animations stepped per frame) |
| `shoot.py` | the scenes: login → home → nav → new outgoing → form → issued → letter → cover → search → approvals → org → reports → English |
| `timeline.py` | the edit: segment in/out, camera keyframes (by element marks), caption timing |
| `render.py` | compositor: camera, cursor + click ripples, frosted captions, cross-fades, scan effect, letter close-up, cards, sound mix |
| `overlays.py` | captions and cards rendered by Chrome (Dubai typeface), logo used exactly as provided |
| `sound.py` | original score (D major, 88 BPM) and interface sounds |
| `export_letter.py` | the filmed letter's page at 300 dpi + the box of the number printed inside it |
| `check_tour.py` | opens the in-app player (user menu → «جولة تعريفية بالنظام») on the copy and checks the film loads |

The finished film is also served by the system at `web/assets/media/nacdw-eims-demo.mp4` (poster
`nacdw-eims-demo.jpg`) and plays from the user menu. `work/` (~600 MB of filmed frames) can be deleted once
no more re-edits are needed; re-editing without it means re-filming.

To change a caption: edit `CAPTIONS` in `overlays.py`, re-run `overlays.py` and `render.py`.
To change pacing or camera: edit `timeline.py` and re-run `render.py` (no re-filming needed).
