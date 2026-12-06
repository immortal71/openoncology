"""Oncologist portal routes.

GET  /api/oncologist/pending  — list assigned results awaiting review
POST /api/oncologist/assign  — assign a result to a verified oncologist (admin)
POST /api/oncologist/review  — record an assigned oncologist's decision
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.oncologist import Oncologist
from models.result import Result
from models.submission import Submission, SubmissionStatus
from models.mutation import Mutation
from routes.auth import get_current_patient
from utils.http import not_found_error
from middleware.rate_limit import limiter, READ_LIMIT, WRITE_LIMIT

router = APIRouter(prefix="/api/oncologist", tags=["oncologist"])


def _require_oncologist(claims: dict = Depends(get_current_patient)) -> dict:
    """Raise 403 if token lacks the 'oncologist' realm role."""
    roles: list[str] = (
        claims.get("realm_access", {}).get("roles", [])
    )
    if "oncologist" not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="oncologist role required",
        )
    return claims


class ReviewRequest(BaseModel):
    submission_id: str
    approved: bool
    notes: str = ""


class AssignRequest(BaseModel):
    submission_id: str
    oncologist_id: str


async def _verified_oncologist(claims: dict, db: AsyncSession) -> Oncologist:
    oncologist = await db.scalar(
        select(Oncologist).where(
            Oncologist.keycloak_id == claims.get("sub"),
            Oncologist.verified.is_(True),
        )
    )
    if oncologist is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="verified oncologist required")
    return oncologist


@router.post("/assign", status_code=status.HTTP_200_OK)
@limiter.limit(WRITE_LIMIT)
async def assign_review(
    request: Request,
    body: AssignRequest,
    claims: dict = Depends(get_current_patient),
    db: AsyncSession = Depends(get_db),
):
    if "admin" not in claims.get("realm_access", {}).get("roles", []):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin role required")

    oncologist = await db.scalar(
        select(Oncologist).where(
            Oncologist.id == body.oncologist_id,
            Oncologist.verified.is_(True),
        )
    )
    if oncologist is None:
        raise not_found_error(request, "Verified oncologist not found")

    result_id = await db.scalar(
        select(Result.id)
        .join(Submission, Result.submission_id == Submission.id)
        .where(Result.submission_id == body.submission_id,
               Submission.status == SubmissionStatus.complete)
    )
    if result_id is None:
        raise not_found_error(request, "Completed result not found")

    assigned = await db.execute(
        update(Result)
        .where(Result.id == result_id,
               Result.oncologist_id.is_(None),
               Result.oncologist_reviewed.is_(False),
               Result.oncologist_reviewed_at.is_(None))
        .values(oncologist_id=oncologist.id,
                oncologist_assigned_at=datetime.now(UTC).replace(tzinfo=None))
    )
    if assigned.rowcount != 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Result already assigned or reviewed")
    await db.commit()
    return {"status": "assigned", "submission_id": body.submission_id, "oncologist_id": oncologist.id}


@router.get("/pending")
@limiter.limit(READ_LIMIT)
async def list_pending(
    request: Request,
    claims: dict = Depends(_require_oncologist),
    db: AsyncSession = Depends(get_db),
):
    """Return only this verified oncologist's assigned, completed cases."""
    oncologist = await _verified_oncologist(claims, db)
    stmt = (
        select(Result, Submission)
        .join(Submission, Result.submission_id == Submission.id)
        .where(Result.oncologist_id == oncologist.id,
               Result.oncologist_reviewed.is_(False),
               Submission.status == SubmissionStatus.complete)
    )
    rows = (await db.execute(stmt)).all()

    output = []
    for result, submission in rows:
        # Count mutations
        mut_count = (
            await db.scalar(
                select(func.count())
                .select_from(Mutation)
                .where(Mutation.submission_id == submission.id)
            )
        )
        targetable_count = (
            await db.scalar(
                select(func.count())
                .select_from(Mutation)
                .where(
                    Mutation.submission_id == submission.id,
                    Mutation.is_targetable == True,  # noqa: E712
                )
            )
        )

        output.append(
            {
                "submission_id": submission.id,
                "patient_email_hash": None,  # deliberately hidden
                "mutation_count": mut_count or 0,
                "targetable_count": targetable_count or 0,
                "created_at": submission.submitted_at.isoformat() if submission.submitted_at else None,
            }
        )

    return output


@router.post("/review", status_code=status.HTTP_200_OK)
@limiter.limit(WRITE_LIMIT)
async def submit_review(
    request: Request,
    body: ReviewRequest,
    claims: dict = Depends(_require_oncologist),
    db: AsyncSession = Depends(get_db),
):
    """Record one decision from the verified oncologist assigned to this case."""
    oncologist = await _verified_oncologist(claims, db)
    result = (await db.execute(
        select(Result)
        .join(Submission, Result.submission_id == Submission.id)
        .where(Result.submission_id == body.submission_id,
               Result.oncologist_id == oncologist.id,
               Submission.status == SubmissionStatus.complete)
    )).scalar_one_or_none()
    if not result:
        raise not_found_error(request, "Assigned result not found")

    reviewed = await db.execute(
        update(Result)
        .where(Result.id == result.id,
               Result.oncologist_id == oncologist.id,
               Result.oncologist_reviewed.is_(False),
               Result.oncologist_reviewed_at.is_(None))
        .values(oncologist_reviewed=True,
                oncologist_approved=body.approved,
                oncologist_reviewed_at=datetime.now(UTC).replace(tzinfo=None),
                oncologist_notes=body.notes if body.approved else f"[FLAGGED] {body.notes}")
    )
    if reviewed.rowcount != 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Result already reviewed")

    await db.commit()
    return {"status": "reviewed", "submission_id": body.submission_id, "approved": body.approved}
