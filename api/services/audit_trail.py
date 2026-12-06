"""
Signing and storage for audit events.

Each row is signed with HMAC-SHA256 under a key derived from SECRET_KEY with a
fixed label, so the signing key is never SECRET_KEY itself. IP addresses are
stored only as a keyed hash: enough to tell whether two requests came from the
same address, without keeping the address.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime

from config import settings

logger = logging.getLogger("openoncology.audit")

_SIGNED_FIELDS = (
    "occurred_at", "request_id", "subject", "claimed_subject",
    "method", "path", "status_code", "ip_hash",
)


def _key() -> bytes:
    return hmac.new(settings.secret_key.encode(), b"openoncology-audit-v1", hashlib.sha256).digest()


def hash_ip(ip: str | None) -> str | None:
    if not ip or ip == "unknown":
        return None
    return hmac.new(_key(), f"ip:{ip}".encode(), hashlib.sha256).hexdigest()


def _canonical(fields: dict) -> bytes:
    values = {}
    for name in _SIGNED_FIELDS:
        value = fields.get(name)
        if isinstance(value, datetime):
            value = value.isoformat(timespec="microseconds")
        values[name] = value
    return json.dumps(values, sort_keys=True, separators=(",", ":")).encode()


def sign(fields: dict) -> str:
    return hmac.new(_key(), _canonical(fields), hashlib.sha256).hexdigest()


def verify(event) -> bool:
    fields = {name: getattr(event, name) for name in _SIGNED_FIELDS}
    return hmac.compare_digest(sign(fields), event.signature)


async def record(session, fields: dict) -> None:
    from models.audit_event import AuditEvent

    session.add(AuditEvent(**fields, signature=sign(fields)))
    await session.commit()
