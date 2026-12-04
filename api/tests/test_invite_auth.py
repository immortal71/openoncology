"""
Invite-code auth (AUTH_MODE=invite).

The properties that matter: only a configured code yields a token, a token only
verifies against this deployment's key, invite mode never falls through to
Keycloak, and keycloak mode never exposes the invite endpoint.
"""
import time

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from config import Settings
from models.patient import Patient
from routes import auth

CODE = "invite-code-alpha-0001"
OTHER = "invite-code-bravo-0002"


@pytest.fixture
def invite_mode(monkeypatch):
    monkeypatch.setattr(auth.settings, "auth_mode", "invite")
    monkeypatch.setattr(auth.settings, "invite_codes", f"{CODE},{OTHER}")
    monkeypatch.setattr(auth.settings, "invite_token_ttl_minutes", 60)


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def _resolve(token: str) -> dict:
    return await auth.get_current_patient(_creds(token))


@pytest.mark.asyncio
async def test_valid_code_returns_token_that_verifies(client, invite_mode):
    res = await client.post("/api/auth/invite", json={"code": CODE})
    assert res.status_code == 200
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600

    payload = await _resolve(body["access_token"])
    assert payload["sub"] == auth._invite_identity(CODE)
    assert payload["realm_access"]["roles"] == ["patient"]


@pytest.mark.asyncio
async def test_wrong_code_is_rejected(client, invite_mode):
    res = await client.post("/api/auth/invite", json={"code": CODE + "x"})
    assert res.status_code == 401
    assert "access_token" not in res.text


@pytest.mark.asyncio
async def test_login_creates_one_patient_per_code(client, invite_mode, db_session):
    for _ in range(2):
        assert (await client.post("/api/auth/invite", json={"code": CODE})).status_code == 200
    assert (await client.post("/api/auth/invite", json={"code": OTHER})).status_code == 200

    rows = (await db_session.execute(select(Patient))).scalars().all()
    ids = sorted(p.keycloak_id for p in rows)
    assert ids == sorted([auth._invite_identity(CODE), auth._invite_identity(OTHER)])
    assert all(p.consent_research_sharing is False for p in rows)


@pytest.mark.asyncio
async def test_distinct_codes_get_distinct_identities(invite_mode):
    assert auth._invite_identity(CODE) != auth._invite_identity(OTHER)


@pytest.mark.asyncio
async def test_endpoint_hidden_outside_invite_mode(client, monkeypatch):
    monkeypatch.setattr(auth.settings, "auth_mode", "keycloak")
    res = await client.post("/api/auth/invite", json={"code": CODE})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_token_signed_with_other_key_is_rejected(invite_mode):
    forged = jwt.encode(
        {"sub": "invite:x", "iss": auth._INVITE_ISSUER, "exp": int(time.time()) + 600},
        b"k" * 32,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc:
        await _resolve(forged)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_expired_token_is_rejected(invite_mode):
    expired = jwt.encode(
        {"sub": "invite:x", "iss": auth._INVITE_ISSUER, "exp": int(time.time()) - 5},
        auth._invite_signing_key(),
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc:
        await _resolve(expired)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_wrong_issuer_is_rejected(invite_mode):
    token = jwt.encode(
        {"sub": "invite:x", "iss": "someone-else", "exp": int(time.time()) + 600},
        auth._invite_signing_key(),
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc:
        await _resolve(token)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_unsigned_token_is_rejected(invite_mode):
    unsigned = jwt.encode(
        {"sub": "invite:x", "iss": auth._INVITE_ISSUER, "exp": int(time.time()) + 600},
        None,
        algorithm="none",
    )
    with pytest.raises(HTTPException) as exc:
        await _resolve(unsigned)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_invite_mode_never_consults_keycloak(invite_mode, monkeypatch):
    async def boom(*args, **kwargs):
        raise AssertionError("JWKS must not be fetched in invite mode")

    monkeypatch.setattr(auth, "_get_jwks", boom)
    with pytest.raises(HTTPException):
        await _resolve("not-a-jwt")


@pytest.mark.parametrize(
    "codes, message",
    [
        ("", "requires INVITE_CODES"),
        ("short", "at least 16"),
        (f"{CODE},{CODE}", "duplicate"),
    ],
)
def test_invite_mode_config_is_validated(codes, message):
    with pytest.raises(ValueError, match=message):
        Settings(
            _env_file=None,
            auth_mode="invite",
            invite_codes=codes,
            secret_key="s" * 64,
            environment="test",
        )


def test_unknown_auth_mode_is_refused():
    with pytest.raises(ValueError, match="AUTH_MODE"):
        Settings(_env_file=None, auth_mode="open", environment="test")


def test_invite_mode_in_production_does_not_need_keycloak_audience():
    cfg = Settings(
        _env_file=None,
        environment="production",
        auth_mode="invite",
        invite_codes=CODE,
        secret_key="s" * 64,
        minio_secret_key="m" * 24,
        keycloak_audience="",
    )
    assert cfg.auth_mode == "invite"


def test_keycloak_mode_in_production_still_requires_audience():
    with pytest.raises(ValueError, match="KEYCLOAK_AUDIENCE"):
        Settings(
            _env_file=None,
            environment="production",
            secret_key="s" * 64,
            minio_secret_key="m" * 24,
            keycloak_audience="",
        )
