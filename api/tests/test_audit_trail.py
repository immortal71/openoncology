"""Requests to patient-data routes leave a signed row in audit_events."""
import base64
import json

import pytest
from sqlalchemy import select

from main import app
from models.audit_event import AuditEvent
from routes import auth
from services import audit_trail

CODE = "audit-invite-code-0001"


def _forged_bearer(sub: str) -> dict:
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).rstrip(b"=").decode()
    return {"Authorization": f"Bearer {header}.{payload}.x"}


async def _events(db_session) -> list[AuditEvent]:
    db_session.expire_all()
    return list((await db_session.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars())


@pytest.fixture
async def real_auth_client(client, monkeypatch):
    monkeypatch.setattr(auth.settings, "auth_mode", "invite")
    monkeypatch.setattr(auth.settings, "invite_codes", CODE)
    app.dependency_overrides.pop(auth.get_current_patient, None)
    return client


@pytest.mark.asyncio
async def test_phi_request_is_stored_with_the_verified_subject(real_auth_client, db_session):
    token = (await real_auth_client.post("/api/auth/invite", json={"code": CODE})).json()["access_token"]
    res = await real_auth_client.get(
        "/api/results/dashboard/all",
        headers={"Authorization": f"Bearer {token}", "X-Forwarded-For": "203.0.113.7"},
    )
    assert res.status_code == 200

    [event] = [e for e in await _events(db_session) if e.path == "/api/results/dashboard/all"]
    assert event.subject == auth._invite_identity(CODE)
    assert event.claimed_subject == auth._invite_identity(CODE)
    assert event.status_code == 200
    assert event.request_id == res.headers["X-Request-Id"]
    assert event.ip_hash and "203.0.113.7" not in event.ip_hash
    assert audit_trail.verify(event)


@pytest.mark.asyncio
async def test_forged_token_is_recorded_as_a_claim_only(real_auth_client, db_session):
    res = await real_auth_client.get("/api/results/dashboard/all", headers=_forged_bearer("someone-else"))
    assert res.status_code == 401

    [event] = [e for e in await _events(db_session) if e.path == "/api/results/dashboard/all"]
    assert event.subject is None
    assert event.claimed_subject == "someone-else"
    assert event.status_code == 401


@pytest.mark.asyncio
async def test_non_phi_route_is_not_stored(client, db_session):
    await client.get("/health")
    assert await _events(db_session) == []


@pytest.mark.asyncio
async def test_an_edited_row_fails_verification(client, db_session):
    await client.get("/api/results/dashboard/all")
    [event] = await _events(db_session)
    assert audit_trail.verify(event)

    event.status_code = 200 if event.status_code != 200 else 404
    assert not audit_trail.verify(event)


@pytest.mark.asyncio
async def test_a_storage_failure_does_not_fail_the_request(client, monkeypatch):
    from middleware import audit

    async def boom(session, fields):
        raise RuntimeError("database down")

    monkeypatch.setattr(audit, "record", boom)
    res = await client.get("/api/results/dashboard/all")
    assert res.status_code == 200


def test_ip_is_hashed_with_a_key_and_unknown_is_dropped():
    assert audit_trail.hash_ip("unknown") is None
    assert audit_trail.hash_ip(None) is None
    assert audit_trail.hash_ip("198.51.100.1") != audit_trail.hash_ip("198.51.100.2")
    assert len(audit_trail.hash_ip("198.51.100.1")) == 64
