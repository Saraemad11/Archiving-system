"""Isolated copy of the system for filming the demo video.

    python demo_instance.py setup   -> copies instance/ (DB via the SQLite backup API, storage, dev key) into the
                                       scratch folder, gives the filmed accounts fresh one-off passwords
                                       (written to VIDEO_CREDENTIALS.json there, never printed) and hides the
                                       demo banner in the COPY only
    python demo_instance.py serve   -> runs the copy on http://127.0.0.1:8030

Nothing here touches the real instance: outgoing numbers issued while filming are consumed in the copy.
"""
import json
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
SRC = PROJECT / "instance"
DST = Path(os.environ.get("EIMS_DEMO_INSTANCE", Path(os.environ.get("TEMP", "/tmp")) / "eims-demo-instance"))
PORT = 8030
FILMED = ["superadmin", "emp1", "archofc"]  # executive director, an employee who asks for approval, archive officer


def env():
    os.environ.update({
        "EIMS_INSTANCE_DIR": str(DST), "EIMS_MFA_ENFORCE": "0", "EIMS_SCHEDULER_ENABLED": "0", "EIMS_BACKUP_DAILY": "0",
        "EIMS_PUBLIC_BASE_URL": f"http://127.0.0.1:{PORT}", "EIMS_SESSION_IDLE_MINUTES": "240",
    })
    sys.path.insert(0, str(PROJECT / "backend"))
    os.chdir(PROJECT / "backend")


def setup():
    if DST.exists():
        shutil.rmtree(DST)
    DST.mkdir(parents=True)
    src = sqlite3.connect(f"file:{(SRC / 'eims.db').as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(DST / "eims.db")
    src.backup(dst)
    dst.close(), src.close()
    shutil.copytree(SRC / "storage", DST / "storage")
    shutil.copy2(SRC / "dev-master.key", DST / "dev-master.key")
    env()
    from sqlalchemy import select
    from app.core.security import hash_password
    from app.db import SessionLocal
    from app.models import User
    from app.models.system import SystemSetting
    db = SessionLocal()
    creds = {}
    for u in db.scalars(select(User).where(User.username.in_(FILMED))):
        pw = secrets.token_urlsafe(14)
        u.password_hash, u.must_change_password, u.failed_logins, u.locked_until = hash_password(pw), False, 0, None
        creds[u.username] = pw
    s = db.get(SystemSetting, "demo_mode") or SystemSetting(key="demo_mode")
    s.value = False
    db.merge(s)
    db.commit()
    db.close()
    (DST / "VIDEO_CREDENTIALS.json").write_text(json.dumps(creds), encoding="utf-8")
    print("demo instance ready:", DST, "accounts:", ", ".join(sorted(creds)))


def serve():
    env()
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    {"setup": setup, "serve": serve}[sys.argv[1]]()
