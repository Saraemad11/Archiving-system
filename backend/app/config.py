"""Runtime configuration from environment variables (optionally a .env file).

No secret is hard-coded. In development a master key is generated once into the
instance directory so the app can run locally; production refuses to start
without EIMS_MASTER_KEY.
"""
from __future__ import annotations

import base64
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(PROJECT_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    env: str = field(default_factory=lambda: os.environ.get("EIMS_ENV", "development"))
    instance_dir: Path = field(default_factory=lambda: Path(os.environ.get("EIMS_INSTANCE_DIR", PROJECT_DIR / "instance")))
    database_url: str = ""
    public_base_url: str = field(default_factory=lambda: os.environ.get("EIMS_PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/"))
    secure_cookies: bool = field(default_factory=lambda: _bool("EIMS_SECURE_COOKIES", False))
    session_idle_minutes: int = field(default_factory=lambda: _int("EIMS_SESSION_IDLE_MINUTES", 30))
    session_absolute_hours: int = field(default_factory=lambda: _int("EIMS_SESSION_ABSOLUTE_HOURS", 12))
    mfa_enforce: bool = field(default_factory=lambda: _bool("EIMS_MFA_ENFORCE", True))
    step_up_minutes: int = field(default_factory=lambda: _int("EIMS_STEP_UP_MINUTES", 10))
    max_upload_mb: int = field(default_factory=lambda: _int("EIMS_MAX_UPLOAD_MB", 50))
    lockout_threshold: int = field(default_factory=lambda: _int("EIMS_LOCKOUT_THRESHOLD", 5))
    lockout_minutes: int = field(default_factory=lambda: _int("EIMS_LOCKOUT_MINUTES", 15))
    scheduler_enabled: bool = field(default_factory=lambda: _bool("EIMS_SCHEDULER_ENABLED", True))
    scheduler_interval_s: int = field(default_factory=lambda: _int("EIMS_SCHEDULER_INTERVAL", 60))
    backup_dir: Path | None = None
    backup_keep: int = field(default_factory=lambda: _int("EIMS_BACKUP_KEEP", 14))
    backup_daily: bool = field(default_factory=lambda: _bool("EIMS_BACKUP_DAILY", True))
    smtp_host: str | None = field(default_factory=lambda: os.environ.get("EIMS_SMTP_HOST") or None)
    smtp_port: int = field(default_factory=lambda: _int("EIMS_SMTP_PORT", 587))
    smtp_user: str | None = field(default_factory=lambda: os.environ.get("EIMS_SMTP_USER") or None)
    smtp_password: str | None = field(default_factory=lambda: os.environ.get("EIMS_SMTP_PASSWORD") or None)
    smtp_from: str | None = field(default_factory=lambda: os.environ.get("EIMS_SMTP_FROM") or None)
    smtp_starttls: bool = field(default_factory=lambda: _bool("EIMS_SMTP_STARTTLS", True))
    clamav_host: str | None = field(default_factory=lambda: os.environ.get("EIMS_CLAMAV_HOST") or None)
    clamav_port: int = field(default_factory=lambda: _int("EIMS_CLAMAV_PORT", 3310))
    trusted_proxy_count: int = field(default_factory=lambda: _int("EIMS_TRUSTED_PROXY_COUNT", 0))
    active_key_id: str = field(default_factory=lambda: os.environ.get("EIMS_ACTIVE_KEY_ID", "k1"))
    master_keys: dict = field(default_factory=dict)

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def storage_dir(self) -> Path:
        return self.instance_dir / "storage"

    def finalize(self) -> "Settings":
        self.instance_dir = Path(self.instance_dir)
        self.instance_dir.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = Path(os.environ.get("EIMS_BACKUP_DIR", self.instance_dir / "backups"))
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.database_url = os.environ.get("EIMS_DATABASE_URL") or f"sqlite:///{(self.instance_dir / 'eims.db').as_posix()}"
        self.master_keys = self._load_keys()
        if self.is_production:
            if not self.secure_cookies:
                raise RuntimeError("Production requires EIMS_SECURE_COOKIES=true (HTTPS).")
            if not os.environ.get("EIMS_MASTER_KEYS") and not os.environ.get("EIMS_MASTER_KEY"):
                raise RuntimeError("Production requires EIMS_MASTER_KEY (or EIMS_MASTER_KEYS) from a secret manager.")
        return self

    def _load_keys(self) -> dict[str, bytes]:
        """EIMS_MASTER_KEYS="k1:<b64>,k2:<b64>" (rotation) or EIMS_MASTER_KEY="<b64>"."""
        keys: dict[str, bytes] = {}
        multi = os.environ.get("EIMS_MASTER_KEYS")
        if multi:
            for part in multi.split(","):
                kid, b64 = part.split(":", 1)
                keys[kid.strip()] = base64.b64decode(b64.strip())
        elif os.environ.get("EIMS_MASTER_KEY"):
            keys[self.active_key_id] = base64.b64decode(os.environ["EIMS_MASTER_KEY"])
        else:
            # Development only: generate once, keep outside source control (instance/ is git-ignored).
            kf = self.instance_dir / "dev-master.key"
            if not kf.exists():
                kf.write_text(base64.b64encode(secrets.token_bytes(32)).decode(), encoding="utf-8")
            keys[self.active_key_id] = base64.b64decode(kf.read_text(encoding="utf-8").strip())
        for kid, k in keys.items():
            if len(k) != 32:
                raise RuntimeError(f"Master key {kid} must be 32 bytes (base64).")
        if self.active_key_id not in keys:
            raise RuntimeError("EIMS_ACTIVE_KEY_ID does not match a configured master key.")
        return keys


settings = Settings().finalize()
