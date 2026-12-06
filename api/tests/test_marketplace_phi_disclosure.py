"""Drug-request detail must not hand a patient's genomic profile to the public.

Found by the S2 sweep in risk_analysis.md section 8.1: walking every mounted
route and asking which ones require no credential, rather than checking that the
guarded ones are guarded.

`GET /api/marketplace/drug-requests/{request_id}` took no authentication and
returned `cancer_type`, `target_gene` and `mutation_profile`, where
mutation_profile is up to 12 HGVS variant notations built by
services/drug_discovery.py. That is a diagnosis plus a genomic profile.

It was not protected by obscurity either. `GET /api/marketplace/drug-requests`
is also unauthenticated and lists every open request id, so the ids needed for
the detail call were being published by the endpoint next to it.

The route sits under `/api/marketplace`, which IS in `_PHI_PREFIXES`, so every
one of those reads was being written to the audit log as a PHI access. The
system recorded the disclosure faithfully while permitting it, which is the
inverse of F11: there the control was missing, here it was present and
reporting on an access that should never have been allowed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

_API_DIR = Path(__file__).resolve().parents[1]
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from models.bid import DrugRequest  # noqa: E402
from models.patient import Patient  # noqa: E402
from models.pharma import PharmaCompany  # noqa: E402
from models.result import Result  # noqa: E402
from models.submission import Submission, SubmissionStatus  # noqa: E402

_PHI_FIELDS = ("mutation_profile", "cancer_type", "target_gene")


@pytest.mark.asyncio
async def test_unrelated_patient_cannot_read_drug_request_detail(client: AsyncClient, db_session):
    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    db_session.add(owner)
    await db_session.flush()
    request = DrugRequest(patient_id=owner.id, drug_spec="Private drug specification", is_open=True)
    db_session.add(request)
    await db_session.commit()

    response = await client.get(f"/api/marketplace/drug-requests/{request.id}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_verified_pharma_can_read_open_drug_request_detail(client: AsyncClient, db_session):
    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    pharma = PharmaCompany(
        name="Verified Research Partner",
        country="US",
        contact_email="patient@test.openoncology.local",
        keycloak_id="test-user-123",
        verified=True,
    )
    db_session.add_all([owner, pharma])
    await db_session.flush()
    request = DrugRequest(patient_id=owner.id, drug_spec="Research specification", is_open=True)
    db_session.add(request)
    await db_session.commit()

    response = await client.get(f"/api/marketplace/drug-requests/{request.id}")
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_patient_listing_excludes_other_patients_requests(client: AsyncClient, db_session, seeded_patient):
    other = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    db_session.add(other)
    await db_session.flush()
    own_request = DrugRequest(patient_id=seeded_patient.id, drug_spec="Owner request", is_open=True)
    other_request = DrugRequest(patient_id=other.id, drug_spec="Private other request", is_open=True)
    db_session.add_all([own_request, other_request])
    await db_session.commit()

    response = await client.get("/api/marketplace/drug-requests")

    assert response.status_code == 200
    assert [item["drug_request_id"] for item in response.json()["requests"]] == [own_request.id]
    assert "Private other request" not in response.text


@pytest.mark.asyncio
async def test_verified_pharma_listing_includes_open_requests(client: AsyncClient, db_session):
    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    pharma = PharmaCompany(
        name="Verified Research Partner",
        country="US",
        contact_email="patient@test.openoncology.local",
        keycloak_id="test-user-123",
        verified=True,
    )
    db_session.add_all([owner, pharma])
    await db_session.flush()
    drug_request = DrugRequest(patient_id=owner.id, drug_spec="Research specification", is_open=True)
    db_session.add(drug_request)
    await db_session.commit()

    response = await client.get("/api/marketplace/drug-requests")

    assert response.status_code == 200
    assert [item["drug_request_id"] for item in response.json()["requests"]] == [drug_request.id]


@pytest.mark.asyncio
async def test_matching_email_without_admin_subject_binding_cannot_read_or_bid(
    client: AsyncClient, db_session
):
    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    pharma = PharmaCompany(
        name="Legacy Unbound Partner",
        country="US",
        contact_email="patient@test.openoncology.local",
        verified=True,
    )
    db_session.add_all([owner, pharma])
    await db_session.flush()
    drug_request = DrugRequest(patient_id=owner.id, drug_spec="Private research specification", is_open=True)
    db_session.add(drug_request)
    await db_session.commit()

    listing = await client.get("/api/marketplace/drug-requests")
    detail = await client.get(f"/api/marketplace/drug-requests/{drug_request.id}")
    bid = await client.post(
        f"/api/marketplace/drug-requests/{drug_request.id}/bids",
        json={"price_usd": 1000, "estimated_weeks": 12},
    )

    assert listing.json()["requests"] == []
    assert detail.status_code == 404
    assert bid.status_code == 403


@pytest.mark.asyncio
async def test_missing_token_subject_cannot_match_unbound_company(client: AsyncClient, db_session):
    from main import app
    from routes.auth import get_current_patient

    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    pharma = PharmaCompany(
        name="Unbound Partner", country="US", contact_email="contact@partner.example", verified=True,
    )
    db_session.add_all([owner, pharma])
    await db_session.flush()
    drug_request = DrugRequest(patient_id=owner.id, drug_spec="Private research specification", is_open=True)
    db_session.add(drug_request)
    await db_session.commit()

    async def missing_subject():
        return {"email": "contact@partner.example", "realm_access": {"roles": []}}

    app.dependency_overrides[get_current_patient] = missing_subject
    listing = await client.get("/api/marketplace/drug-requests")
    detail = await client.get(f"/api/marketplace/drug-requests/{drug_request.id}")
    bid = await client.post(
        f"/api/marketplace/drug-requests/{drug_request.id}/bids",
        json={"price_usd": 1000, "estimated_weeks": 12},
    )
    assert listing.json()["requests"] == []
    assert detail.status_code == 404
    assert bid.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_bind_and_revoke_verified_company_identity(client: AsyncClient, db_session):
    from main import app
    from routes.auth import get_current_patient

    pharma = PharmaCompany(
        name="Verified Research Partner",
        country="US",
        contact_email="contact@partner.example",
        verified=True,
    )
    db_session.add(pharma)
    await db_session.commit()

    forbidden = await client.post(
        f"/api/pharma/bind/{pharma.id}", json={"keycloak_id": "partner-subject"}
    )
    assert forbidden.status_code == 403

    async def admin():
        return {"sub": "admin-subject", "realm_access": {"roles": ["admin"]}}

    app.dependency_overrides[get_current_patient] = admin
    bound = await client.post(
        f"/api/pharma/bind/{pharma.id}", json={"keycloak_id": "partner-subject"}
    )
    assert bound.status_code == 200
    duplicate = await client.post(
        f"/api/pharma/bind/{pharma.id}", json={"keycloak_id": "other-subject"}
    )
    assert duplicate.status_code == 409
    revoked = await client.delete(f"/api/pharma/bind/{pharma.id}")
    assert revoked.status_code == 200
    await db_session.refresh(pharma)
    assert pharma.keycloak_id is None


@pytest.mark.asyncio
async def test_unverified_pharma_listing_excludes_other_patients(client: AsyncClient, db_session):
    owner = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    pharma = PharmaCompany(
        name="Unverified Research Partner",
        country="US",
        contact_email="patient@test.openoncology.local",
        keycloak_id="test-user-123",
        verified=False,
    )
    db_session.add_all([owner, pharma])
    await db_session.flush()
    db_session.add(DrugRequest(patient_id=owner.id, drug_spec="Private specification", is_open=True))
    await db_session.commit()

    response = await client.get("/api/marketplace/drug-requests")

    assert response.status_code == 200
    assert response.json()["requests"] == []


@pytest.mark.asyncio
async def test_request_cannot_link_another_patients_result(client: AsyncClient, db_session, seeded_patient):
    other = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    db_session.add(other)
    await db_session.flush()
    submission = Submission(patient_id=other.id, cancer_type="Private diagnosis", status=SubmissionStatus.complete)
    db_session.add(submission)
    await db_session.flush()
    result = Result(submission_id=submission.id, has_targetable_mutation=True)
    db_session.add(result)
    await db_session.commit()

    response = await client.post(
        "/api/marketplace/drug-requests",
        json={"drug_spec": "A sufficiently long research specification", "result_id": result.id},
    )

    assert response.status_code == 404
    assert (await db_session.execute(select(DrugRequest))).scalars().all() == []


@pytest.mark.asyncio
async def test_request_can_link_owners_result(client: AsyncClient, db_session, seeded_submission):
    result = await db_session.scalar(
        select(Result).where(Result.submission_id == seeded_submission.id)
    )

    response = await client.post(
        "/api/marketplace/drug-requests",
        json={"drug_spec": "A sufficiently long research specification", "result_id": result.id},
    )

    assert response.status_code == 201


@pytest.mark.asyncio
async def test_legacy_cross_patient_result_link_is_not_followed(client: AsyncClient, db_session, seeded_patient):
    other = Patient(keycloak_id="other-patient", email_hash="other-patient-hash")
    db_session.add(other)
    await db_session.flush()
    submission = Submission(patient_id=other.id, cancer_type="Private diagnosis", status=SubmissionStatus.complete)
    db_session.add(submission)
    await db_session.flush()
    result = Result(submission_id=submission.id, has_targetable_mutation=True, target_gene="PRIVATE_GENE")
    db_session.add(result)
    await db_session.flush()
    request = DrugRequest(
        patient_id=seeded_patient.id,
        result_id=result.id,
        drug_spec="A sufficiently long research specification",
        discovery_brief={"mutation_profile": ["PRIVATE_GENE"]},
        is_open=True,
    )
    db_session.add(request)
    await db_session.commit()

    response = await client.get(f"/api/marketplace/drug-requests/{request.id}")

    assert response.status_code == 404
    assert "Private diagnosis" not in response.text
    assert "PRIVATE_GENE" not in response.text


def _detail_route():
    from main import app

    def walk(routes):
        for route in routes:
            path = getattr(route, "path", None)
            if isinstance(path, str) and path.endswith("/drug-requests/{request_id}"):
                yield route
            inner = getattr(route, "original_router", None) or route
            nested = getattr(inner, "routes", None)
            if nested and inner is not route:
                yield from walk(nested)

    found = list(walk(app.routes))
    assert found, "drug-request detail route is not mounted; the walk is broken"
    return found[0]


def _dependency_names(route) -> set[str]:
    names: set[str] = set()
    dependant = getattr(route, "dependant", None)
    stack = [dependant] if dependant is not None else []
    while stack:
        node = stack.pop()
        call = getattr(node, "call", None)
        name = getattr(call, "__name__", None)
        if name:
            names.add(name)
        stack.extend(getattr(node, "dependencies", []) or [])
    return names


class TestDrugRequestDetailRequiresACredential:
    def test_route_is_mounted(self):
        assert _detail_route() is not None

    def test_detail_route_demands_authentication(self):
        """The regression that matters: no credential, no patient genomics."""
        names = _dependency_names(_detail_route())
        assert "get_current_patient" in names, (
            "GET /api/marketplace/drug-requests/{request_id} returns cancer_type "
            "and mutation_profile and must not be reachable anonymously"
        )


class TestDrugRequestListingRequiresACredential:
    """Free-text requests and result IDs must not be public."""

    def test_listing_route_demands_authentication(self):
        from main import app

        def walk(routes):
            for route in routes:
                path = getattr(route, "path", None)
                if isinstance(path, str) and path.endswith("/drug-requests"):
                    yield route
                inner = getattr(route, "original_router", None) or route
                nested = getattr(inner, "routes", None)
                if nested and inner is not route:
                    yield from walk(nested)

        routes = list(walk(app.routes))
        assert routes, "listing route missing"
        assert "get_current_patient" in _dependency_names(routes[0])

    def test_listing_source_does_not_emit_a_mutation_profile(self):
        """A future edit that adds genomics to the public listing fails here."""
        source = (_API_DIR / "routes" / "marketplace.py").read_text(encoding="utf-8")
        start = source.index("async def list_drug_requests")
        end = source.index("async def get_drug_request_detail")
        listing = source[start:end]
        assert "mutation_profile" not in listing, (
            "the public listing must not expose a patient's variant profile"
        )


class TestEveryPhiPrefixedRouteIsAuthenticated:
    """Generalise the finding instead of fixing one route and moving on.

    A route under a PHI prefix that anyone can call is the defect class this
    file exists for. Anything intentionally public under those prefixes has to
    be named here with a reason, so the exemption is a decision on the record
    rather than an omission nobody noticed.
    """

    _INTENTIONALLY_PUBLIC = {
        # Stripe redirects the pharma's browser here with no Authorization
        # header, so it cannot require a token. Hardened in F13 to return the
        # same shape for every id and disclose only whether onboarding finished.
        "/api/stripe/connect/return/{pharma_id}",
        # Public directory of pharma companies and their application form.
        # Company records, not patient records.
        "/api/marketplace/pharma",
        "/api/marketplace/nearby-pharmacies",
        "/api/pharma/",
        "/api/pharma/apply",
        "/api/pharma/{company_id}",
        # A campaign page the patient chose to publish. The query filters on
        # is_public and is_active, so only campaigns deliberately made public
        # are served: a consented disclosure, not an access-control gap.
        "/api/crowdfund/{slug}",
        # Donation intent. Returns a Stripe client_secret and no patient data,
        # and must stay open so anyone can give without an account.
        "/api/crowdfund/{slug}/donate",
    }

    def test_no_unlisted_phi_route_is_anonymous(self):
        from main import app
        from middleware.audit import _PHI_PREFIXES

        guards = {
            "get_current_patient",
            "_require_admin",
            "_require_oncologist",
            "get_current_user",
        }
        offenders = []

        def walk(routes):
            for route in routes:
                path = getattr(route, "path", None)
                methods = getattr(route, "methods", None)
                if isinstance(path, str) and methods:
                    if any(path.startswith(p) for p in _PHI_PREFIXES):
                        if path not in self._INTENTIONALLY_PUBLIC:
                            if not (_dependency_names(route) & guards):
                                offenders.append(path)
                inner = getattr(route, "original_router", None) or route
                nested = getattr(inner, "routes", None)
                if nested and inner is not route:
                    walk(nested)

        walk(app.routes)
        assert not sorted(set(offenders)), (
            "PHI-prefixed routes reachable with no credential: "
            f"{sorted(set(offenders))}"
        )
