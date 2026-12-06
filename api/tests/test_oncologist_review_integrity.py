"""The review queue and final export must reflect a verified, assigned decision."""

import pytest
from sqlalchemy import select

from main import app
from models.mutation import Mutation
from models.oncologist import Oncologist
from models.result import Result
from routes.auth import get_current_patient


async def _identity(subject: str, role: str):
    return {"sub": subject, "realm_access": {"roles": [role]}}


async def _clinician(db_session, subject: str = "clinician-1", verified: bool = True):
    clinician = Oncologist(keycloak_id=subject, name="Dr Test", verified=verified)
    db_session.add(clinician)
    await db_session.commit()
    await db_session.refresh(clinician)
    return clinician


@pytest.mark.asyncio
async def test_unverified_oncologist_cannot_list_or_review(client, db_session, seeded_submission):
    await _clinician(db_session, verified=False)

    async def oncologist():
        return await _identity("clinician-1", "oncologist")

    app.dependency_overrides[get_current_patient] = oncologist
    queue = await client.get("/api/oncologist/pending")
    review = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": True,
    })
    assert queue.status_code == 403
    assert review.status_code == 403


@pytest.mark.asyncio
async def test_admin_assignment_scopes_queue_and_review(client, db_session, seeded_submission):
    clinician = await _clinician(db_session)
    other = await _clinician(db_session, subject="clinician-2")

    async def admin():
        return await _identity("administrator", "admin")

    async def oncologist():
        return await _identity("clinician-1", "oncologist")

    async def other_oncologist():
        return await _identity("clinician-2", "oncologist")

    app.dependency_overrides[get_current_patient] = oncologist
    assert (await client.get("/api/oncologist/pending")).json() == []
    unassigned = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": True,
    })
    assert unassigned.status_code == 404
    forbidden = await client.post("/api/oncologist/assign", json={
        "submission_id": seeded_submission.id, "oncologist_id": clinician.id,
    })
    assert forbidden.status_code == 403

    app.dependency_overrides[get_current_patient] = admin
    assigned = await client.post("/api/oncologist/assign", json={
        "submission_id": seeded_submission.id, "oncologist_id": clinician.id,
    })
    assert assigned.status_code == 200
    duplicate = await client.post("/api/oncologist/assign", json={
        "submission_id": seeded_submission.id, "oncologist_id": other.id,
    })
    assert duplicate.status_code == 409

    app.dependency_overrides[get_current_patient] = other_oncologist
    assert (await client.get("/api/oncologist/pending")).json() == []
    cross_case = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": True,
    })
    assert cross_case.status_code == 404

    app.dependency_overrides[get_current_patient] = oncologist
    queue = await client.get("/api/oncologist/pending")
    assert [item["submission_id"] for item in queue.json()] == [seeded_submission.id]
    approved = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": True, "notes": "Reviewed evidence",
    })
    assert approved.status_code == 200
    assert approved.json()["approved"] is True
    repeated = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": False,
    })
    assert repeated.status_code == 409

    result = await db_session.scalar(select(Result).where(Result.submission_id == seeded_submission.id))
    await db_session.refresh(result)
    assert result.oncologist_id == clinician.id
    assert result.oncologist_assigned_at is not None
    assert result.oncologist_reviewed_at is not None
    assert result.oncologist_approved is True

    async def patient():
        return await _identity("test-user-123", "patient")

    app.dependency_overrides[get_current_patient] = patient
    report = await client.get(f"/api/fhir/DiagnosticReport/{seeded_submission.id}")
    assert report.status_code == 200
    assert report.json()["status"] == "final"


@pytest.mark.asyncio
async def test_flagged_case_stays_preliminary_in_fhir_and_results(client, db_session, seeded_submission):
    clinician = await _clinician(db_session)
    result = await db_session.scalar(select(Result).where(Result.submission_id == seeded_submission.id))
    result.oncologist_id = clinician.id
    await db_session.commit()

    async def oncologist():
        return await _identity("clinician-1", "oncologist")

    app.dependency_overrides[get_current_patient] = oncologist
    flagged = await client.post("/api/oncologist/review", json={
        "submission_id": seeded_submission.id, "approved": False,
        "notes": "Confirm coverage before interpretation",
    })
    assert flagged.status_code == 200

    async def patient():
        return await _identity("test-user-123", "patient")

    app.dependency_overrides[get_current_patient] = patient
    report = await client.get(f"/api/fhir/DiagnosticReport/{seeded_submission.id}")
    assert report.status_code == 200
    assert report.json()["status"] == "preliminary"
    mutation_id = await db_session.scalar(
        select(Mutation.id).where(Mutation.submission_id == seeded_submission.id)
    )
    observation = await client.get(f"/api/fhir/Observation/{mutation_id}")
    assert observation.status_code == 200
    assert observation.json()["status"] == "preliminary"
    result_response = await client.get(f"/api/results/{seeded_submission.id}")
    assert result_response.status_code == 200
    assert result_response.json()["oncologist_approved"] is False
    assert result_response.json()["intended_use"]["clinician_reviewed"] is False
