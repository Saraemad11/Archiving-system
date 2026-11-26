"""Outbound delivery jobs: signed webhooks and the e-mail outbox.

webhook_delivery: POSTs pending WebhookDelivery payloads with
    X-EIMS-Event, X-EIMS-Delivery, X-EIMS-Signature: sha256=<HMAC-SHA256(body, secret)>
  (10 s timeout). Failures are retried after 1m, 5m, 30m, 2h, 12h; then the delivery
  is marked dead. Every attempt is written to IntegrationLog.
email_outbox: sends queued EmailOutbox rows with smtplib only when EIMS_SMTP_HOST is
  set. Without SMTP the rows are marked not_configured — nothing is pretended sent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import smtplib
import time
from datetime import timedelta
from email.message import EmailMessage

import httpx
from sqlalchemy import or_, select

from ..config import settings
from ..core.crypto import decrypt_field
from ..db import SessionLocal
from ..models import EmailOutbox, IntegrationLog, WebhookDelivery, WebhookSubscription, utcnow
from .scheduler import job

BACKOFF_S = (60, 300, 1800, 7200, 43200)  # 1m, 5m, 30m, 2h, 12h
WEBHOOK_TIMEOUT_S = 10
BATCH = 50
EMAIL_MAX_ATTEMPTS = 5


def sign_body(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _body(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _fail(d: WebhookDelivery, now, error: str, code: int | None) -> str:
    d.attempts = (d.attempts or 0) + 1
    d.last_error, d.last_status_code = error[:2000], code
    if d.attempts > len(BACKOFF_S):
        d.status, d.next_attempt_at = "dead", None
        return "error"
    d.status = "failed"
    d.next_attempt_at = now + timedelta(seconds=BACKOFF_S[d.attempts - 1])
    return "retry"


def deliver_one(db, d: WebhookDelivery, client: httpx.Client) -> str:
    now = utcnow()
    sub = db.get(WebhookSubscription, d.subscription_id)
    if sub is None or not sub.is_active:
        d.status, d.next_attempt_at, d.last_error = "dead", None, "الاشتراك غير نشط"
        return "dead"
    body = _body(d.payload or {})
    t0 = time.perf_counter()
    code, err = None, None
    try:
        secret = decrypt_field(sub.secret_enc) or ""
    except Exception as e:  # e.g. the key that encrypted the secret was retired
        secret, err = None, f"تعذر فك تشفير سر الاشتراك: {type(e).__name__}"
    if secret is not None:
        headers = {
            "Content-Type": "application/json; charset=utf-8", "User-Agent": "NACDW-EIMS-Webhooks/1.0",
            "X-EIMS-Event": d.event_type, "X-EIMS-Delivery": d.id, "X-EIMS-Signature": sign_body(secret, body),
        }
        try:
            r = client.post(sub.url, content=body, headers=headers)
            code = r.status_code
            if not 200 <= code < 300:
                err = f"HTTP {code}: {r.text[:300]}"
        except httpx.HTTPError as e:
            err = f"{type(e).__name__}: {e}"[:500]
    ms = int((time.perf_counter() - t0) * 1000)
    if err is None:
        d.status, d.delivered_at, d.last_status_code, d.last_error = "delivered", now, code, None
        d.attempts = (d.attempts or 0) + 1
        d.next_attempt_at = None
        log_status = "ok"
    else:
        log_status = _fail(d, now, err, code)
    db.add(IntegrationLog(direction="outbound", system=f"webhook:{sub.name}"[:60], operation=d.event_type[:80],
                          status=log_status, http_status=code, detail=(err or f"delivery {d.id}")[:2000],
                          duration_ms=ms))
    return d.status


@job("webhook_delivery")
def webhook_delivery() -> dict:
    db = SessionLocal()
    stats: dict[str, int] = {}
    try:
        now = utcnow()
        due = db.execute(select(WebhookDelivery).where(
            WebhookDelivery.status.in_(("pending", "failed")),
            or_(WebhookDelivery.next_attempt_at.is_(None), WebhookDelivery.next_attempt_at <= now))
            .order_by(WebhookDelivery.created_at).limit(BATCH)).scalars().all()
        if not due:
            return {"processed": 0}
        with httpx.Client(timeout=WEBHOOK_TIMEOUT_S, follow_redirects=False) as client:
            for d in due:
                st = deliver_one(db, d, client)
                stats[st] = stats.get(st, 0) + 1
                db.commit()  # persist each attempt so a crash never re-sends silently
        return {"processed": len(due), **stats}
    finally:
        db.close()


def _send_email(e: EmailOutbox) -> None:
    msg = EmailMessage()
    msg["Subject"] = e.subject
    msg["From"] = settings.smtp_from or settings.smtp_user or "no-reply@localhost"
    msg["To"] = e.to_address
    msg.set_content(e.body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
        if settings.smtp_starttls:
            s.starttls()
        if settings.smtp_user:
            s.login(settings.smtp_user, settings.smtp_password or "")
        s.send_message(msg)


@job("email_outbox")
def email_outbox() -> dict:
    db = SessionLocal()
    try:
        now = utcnow()
        if not settings.smtp_host:
            rows = db.execute(select(EmailOutbox).where(EmailOutbox.status == "queued")).scalars().all()
            for e in rows:
                e.status, e.last_error = "not_configured", "لم يتم ضبط خادم SMTP"
            db.commit()
            return {"sent": 0, "not_configured": len(rows)}
        rows = db.execute(select(EmailOutbox).where(
            or_(EmailOutbox.status == "queued",
                (EmailOutbox.status == "failed") & (EmailOutbox.attempts < EMAIL_MAX_ATTEMPTS)),
            or_(EmailOutbox.next_attempt_at.is_(None), EmailOutbox.next_attempt_at <= now))
            .order_by(EmailOutbox.created_at).limit(BATCH)).scalars().all()
        sent = failed = 0
        for e in rows:
            t0 = time.perf_counter()
            try:
                _send_email(e)
                e.status, e.sent_at, e.last_error = "sent", utcnow(), None
                e.attempts = (e.attempts or 0) + 1
                sent += 1
                status, detail = "ok", f"email {e.id} ({e.purpose})"
            except (smtplib.SMTPException, OSError) as ex:
                e.attempts = (e.attempts or 0) + 1
                e.last_error = f"{type(ex).__name__}: {ex}"[:2000]
                e.status = "failed"
                e.next_attempt_at = utcnow() + timedelta(seconds=BACKOFF_S[min(e.attempts, len(BACKOFF_S)) - 1])
                failed += 1
                status, detail = "error", e.last_error
            db.add(IntegrationLog(direction="outbound", system="smtp", operation=f"email.{e.purpose}"[:80], status=status,
                                  detail=detail, duration_ms=int((time.perf_counter() - t0) * 1000)))
            db.commit()
        return {"sent": sent, "failed": failed}
    finally:
        db.close()
