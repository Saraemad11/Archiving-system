"""Management commands:  python -m app.cli <command>

  init-db              create/upgrade schema (Alembic) and install audit triggers
  seed [--no-demo]     reference data (+ labelled demo data)
  create-superadmin    interactive creation of the first real super admin
  bootstrap            hosted deploys: init-db + seed + first admin from env + registry (every start, idempotent)
  backup / restore     see services/backup.py
  verify-audit         check the audit hash chain
"""
from __future__ import annotations

import getpass
import sys


def init_db() -> None:
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from .core.audit import install_append_only_triggers
    from .db import engine
    from .models import Base
    ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    if ini.exists():
        from sqlalchemy import inspect
        cfg = Config(str(ini))
        cfg.set_main_option("script_location", str(ini.parent / "migrations"))
        tables = set(inspect(engine).get_table_names())
        if "alembic_version" not in tables and "users" in tables:
            command.stamp(cfg, "head")  # database created before migrations were introduced
        command.upgrade(cfg, "head")
    else:  # fallback for environments without the migrations folder
        Base.metadata.create_all(engine)
    install_append_only_triggers()
    print("schema ready")


def create_superadmin() -> None:
    from sqlalchemy import select

    from .core.security import hash_password, password_policy_errors
    from .db import SessionLocal
    from .models import ConfidentialityLevel, Role, User, UserRole
    db = SessionLocal()
    username = input("username: ").strip().lower()
    display = input("display name: ").strip()
    pw = getpass.getpass("password: ")
    errs = password_policy_errors(pw, username)
    if errs:
        sys.exit("; ".join(errs))
    role = db.execute(select(Role).where(Role.code == "super_admin")).scalar_one()
    lvl = db.execute(select(ConfidentialityLevel).where(ConfidentialityLevel.code == "internal")).scalar_one()
    u = User(username=username, display_name=display, password_hash=hash_password(pw), status="active",
             must_change_password=False, clearance_level_id=lvl.id)
    db.add(u)
    db.flush()
    db.add(UserRole(user_id=u.id, role_id=role.id, scope="global", reason="initial super admin (CLI)"))
    db.commit()
    print("super admin created; MFA enrolment is required at first login when EIMS_MFA_ENFORCE=true")


def bootstrap() -> None:
    """One step for hosted deploys (e.g. Render), safe to run on every start: schema, reference data, the first
    super admin from EIMS_ADMIN_USERNAME / EIMS_ADMIN_PASSWORD (only while none exists), and — on the very first
    run — the outgoing-code registry from app/data/registry.json."""
    import json
    import os
    from pathlib import Path

    from sqlalchemy import select

    from .seed import run
    init_db()
    run(demo=os.environ.get("EIMS_SEED_DEMO", "").strip().lower() in ("1", "true", "yes"))
    from .core.security import hash_password, password_policy_errors
    from .db import SessionLocal
    from .models import AddressedEntity, ConfidentialityLevel, Correspondent, Role, User, UserRole
    from .models.base import utcnow
    db = SessionLocal()
    try:
        role = db.execute(select(Role).where(Role.code == "super_admin")).scalar_one()
        has_admin = db.execute(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                               .where(UserRole.role_id == role.id, User.status == "active")).first()
        if not has_admin:
            username = (os.environ.get("EIMS_ADMIN_USERNAME") or "").strip().lower()
            pw = os.environ.get("EIMS_ADMIN_PASSWORD") or ""
            if not (username and pw):
                sys.exit("No super admin yet: set EIMS_ADMIN_USERNAME and EIMS_ADMIN_PASSWORD, then deploy again.")
            errs = password_policy_errors(pw, username)
            if errs:
                sys.exit("EIMS_ADMIN_PASSWORD rejected: " + "; ".join(errs))
            lvl = db.execute(select(ConfidentialityLevel).where(ConfidentialityLevel.code == "internal")).scalar_one()
            u = User(username=username, display_name=(os.environ.get("EIMS_ADMIN_NAME") or "المدير التنفيذي").strip(),
                     password_hash=hash_password(pw), status="active", must_change_password=False,
                     password_changed_at=utcnow(), clearance_level_id=lvl.id)
            db.add(u)
            db.flush()
            db.add(UserRole(user_id=u.id, role_id=role.id, scope="global", reason="initial super admin (deploy bootstrap)"))
            print(f"super admin '{username}' created")
        reg = Path(__file__).resolve().parent / "data" / "registry.json"
        if reg.exists() and not db.execute(select(Correspondent.id)).first() and not db.execute(select(AddressedEntity.id)).first():
            data = json.loads(reg.read_text(encoding="utf-8"))
            for r in data.get("correspondents", []):
                db.add(Correspondent(code=r["code"], name=r["name"], title=r.get("title"), sort_order=r.get("sort_order") or 0))
            for r in data.get("entities", []):
                db.add(AddressedEntity(code=r["code"], name=r["name"], category=r.get("category") or "member", sort_order=r.get("sort_order") or 0))
            print(f"registry loaded: {len(data.get('correspondents', []))} issuers, {len(data.get('entities', []))} entities")
        db.commit()
    finally:
        db.close()
    print("bootstrap complete")


def main(argv: list[str]) -> None:
    if not argv:
        print(__doc__)
        return
    cmd = argv[0]
    if cmd == "init-db":
        init_db()
    elif cmd == "seed":
        from .seed import run
        path = run(demo="--no-demo" not in argv)
        print("seed complete" + (f"; demo credentials written to {path}" if path else ""))
    elif cmd == "create-superadmin":
        create_superadmin()
    elif cmd == "bootstrap":
        bootstrap()
    elif cmd == "verify-audit":
        from .core.audit import verify_chain
        print(verify_chain())
    elif cmd in ("backup", "restore", "verify-backup"):
        from .services import backup
        print(getattr(backup, "cli_" + cmd.replace("-", "_"))(argv[1:]))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
