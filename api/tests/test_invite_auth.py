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
SHORT_CODE = "604281"


@pytest.fixture
def invite_mode(monkeypatch):
    monkeypatch.setattr(auth.settings, "auth_mode", "invite")
    monkeypatch.setattr(auth.settings, "invite_codes", f"{CODE},{OTHER}")
    monkeypatch.setattr(auth.settings, "invite_token_ttl_minutes", 60)


@pytest.fixture
def short_code_mode(invite_mode, monkeypatch):
    monkeypatch.setattr(auth.settings, "invite_short_code", SHORT_CODE)
    monkeypatch.setattr(auth.settings, "invite_short_code_expires_at", int(time.time()) + 86400)

    class FakeRedis:
        attempts = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def incr(self, key):
            self.attempts += 1
            return self.attempts

        async def expire(self, key, seconds):
            assert seconds > 0

    fake = FakeRedis()
    monkeypatch.setattr(auth.redis_asyncio, "from_url", lambda url: fake)
    return fake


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
async def test_short_code_uses_existing_invite_identity(client, short_code_mode):
    res = await client.post("/api/auth/invite", json={"code": SHORT_CODE})
    assert res.status_code == 200
    payload = await _resolve(res.json()["access_token"])
    assert payload["sub"] == auth._invite_identity(CODE)
    assert short_code_mode.attempts == 1


@pytest.mark.asyncio
async def test_short_code_rejects_wrong_code_and_locks_after_20_attempts(short_code_mode):
    for _ in range(20):
        assert await auth._match_short_invite_code("000000") is None
    with pytest.raises(HTTPException) as exc:
        await auth._match_short_invite_code(SHORT_CODE)
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_expired_short_code_does_not_use_redis(short_code_mode, monkeypatch):
    monkeypatch.setattr(auth.settings, "invite_short_code_expires_at", int(time.time()) - 1)
    assert await auth._match_short_invite_code(SHORT_CODE) is None
    assert short_code_mode.attempts == 0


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


@pytest.mark.parametrize("short_code", ["12345", "1234567", "１２３４５６", "abcdef"])
def test_short_code_requires_exactly_six_ascii_digits(short_code):
    with pytest.raises(ValueError, match="six ASCII digits"):
        Settings(
            _env_file=None,
            auth_mode="invite",
            invite_codes=CODE,
            invite_short_code=short_code,
            invite_short_code_expires_at=1234567890,
            secret_key="s" * 64,
            environment="test",
        )


def test_short_code_requires_expiry():
    with pytest.raises(ValueError, match="Unix timestamp"):
        Settings(
            _env_file=None,
            auth_mode="invite",
            invite_codes=CODE,
            invite_short_code=SHORT_CODE,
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


@pytest.fixture
async def real_token_client(client, invite_mode):
    from main import app

    app.dependency_overrides.pop(auth.get_current_patient, None)
    return client


async def _login(client, code: str) -> dict:
    res = await client.post("/api/auth/invite", json={"code": code})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def _seed_complete_submission(db_session, code: str) -> str:
    from models.result import Result
    from models.submission import Submission, SubmissionStatus

    patient = (await db_session.execute(
        select(Patient).where(Patient.keycloak_id == auth._invite_identity(code))
    )).scalar_one()
    submission = Submission(
        patient_id=patient.id,
        cancer_type="Lung adenocarcinoma",
        status=SubmissionStatus.complete,
    )
    db_session.add(submission)
    await db_session.flush()
    db_session.add(Result(
        submission_id=submission.id,
        has_targetable_mutation=False,
        summary_text="Synthetic isolation fixture.",
        oncologist_reviewed=False,
    ))
    await db_session.commit()
    return submission.id


@pytest.mark.asyncio
async def test_two_codes_resolve_to_different_token_subjects(real_token_client):
    alpha = await _login(real_token_client, CODE)
    bravo = await _login(real_token_client, OTHER)

    alpha_me = (await real_token_client.get("/api/auth/me", headers=alpha)).json()
    bravo_me = (await real_token_client.get("/api/auth/me", headers=bravo)).json()
    assert alpha_me["id"] == auth._invite_identity(CODE)
    assert bravo_me["id"] == auth._invite_identity(OTHER)
    assert alpha_me["id"] != bravo_me["id"]


@pytest.mark.asyncio
async def test_codes_cannot_read_each_others_status_or_results(real_token_client, db_session):
    alpha = await _login(real_token_client, CODE)
    bravo = await _login(real_token_client, OTHER)
    submission_id = await _seed_complete_submission(db_session, CODE)

    own_status = await real_token_client.get(f"/api/submit/{submission_id}/status", headers=alpha)
    own_results = await real_token_client.get(f"/api/results/{submission_id}", headers=alpha)
    assert own_status.status_code == 200
    assert own_results.status_code == 200
    assert own_results.json()["submission_id"] == submission_id

    for path in (
        f"/api/submit/{submission_id}/status",
        f"/api/results/{submission_id}",
        f"/api/results/{submission_id}/patient-letter.pdf",
        f"/api/results/{submission_id}/oncologist-report.pdf",
    ):
        res = await real_token_client.get(path, headers=bravo)
        assert res.status_code == 404, path
        assert "Synthetic isolation fixture" not in res.text


@pytest.mark.asyncio
async def test_dashboard_lists_only_the_callers_submissions(real_token_client, db_session):
    alpha = await _login(real_token_client, CODE)
    bravo = await _login(real_token_client, OTHER)
    alpha_id = await _seed_complete_submission(db_session, CODE)
    bravo_id = await _seed_complete_submission(db_session, OTHER)

    alpha_ids = {s["submission_id"] for s in
                 (await real_token_client.get("/api/results/dashboard/all", headers=alpha)).json()}
    bravo_ids = {s["submission_id"] for s in
                 (await real_token_client.get("/api/results/dashboard/all", headers=bravo)).json()}
    assert alpha_ids == {alpha_id}
    assert bravo_ids == {bravo_id}


@pytest.mark.asyncio
async def test_revoked_code_cannot_log_in_again(real_token_client, monkeypatch):
    await _login(real_token_client, OTHER)
    monkeypatch.setattr(auth.settings, "invite_codes", CODE)
    res = await real_token_client.post("/api/auth/invite", json={"code": OTHER})
    assert res.status_code == 401
