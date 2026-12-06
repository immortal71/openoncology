"""FHIR R4 export routes.

Endpoints:
  GET /api/fhir/DiagnosticReport/{submission_id}
      Returns an HL7 FHIR R4 DiagnosticReport resource for the patient's
      genomic analysis result.

  GET /api/fhir/Observation/{mutation_id}
      Returns an HL7 FHIR R4 Observation resource (Variant profile) for
      a single somatic mutation.

Both endpoints are authenticated (patient token required) to ensure only
authorised patients and clinicians can export PHI as FHIR resources.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database import get_db
from models.mutation import Mutation
from models.patient import Patient
from models.submission import Submission
from routes.auth import get_current_patient
from services.fhir_export import build_diagnostic_report, build_observation
from services.sample_qc import qc_allows_recommendations
from utils.http import conflict_error, not_found_error
from middleware.rate_limit import limiter, READ_LIMIT

router = APIRouter(prefix="/api/fhir", tags=["fhir"])

# FHIR JSON content type per R4 spec §2.6.6
_FHIR_CONTENT_TYPE = "application/fhir+json; fhirVersion=4.0"


@router.get("/DiagnosticReport/{submission_id}", response_class=JSONResponse)
@limiter.limit(READ_LIMIT)
async def get_diagnostic_report(
    submission_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(get_current_patient),
):
    """Return a FHIR R4 DiagnosticReport for a submission.

    The report includes references to all Observation resources (mutations)
    and a conclusion derived from the AI analysis summary.
    """
    keycloak_id = token_payload.get("sub")

    submission = (await db.execute(
        select(Submission)
        .join(Patient)
        .where(
            Submission.id == submission_id,
            Patient.keycloak_id == keycloak_id,
        )
        .options(selectinload(Submission.mutations), selectinload(Submission.result))
    )).scalar_one_or_none()

    if not submission:
        raise not_found_error(request, "Submission not found or access denied.")
    if submission.result and not qc_allows_recommendations(submission.sample_qc):
        raise conflict_error(request, "Quality control did not permit export of this result.")

    patient = (await db.execute(
        select(Patient).where(Patient.keycloak_id == keycloak_id)
    )).scalar_one_or_none()

    patient_fhir_ref = f"Patient/{patient.id}" if patient else "Patient/unknown"

    report = build_diagnostic_report(
        submission=submission,
        result=submission.result,
        mutations=submission.mutations,
        patient_id_fhir=patient_fhir_ref,
    )

    return JSONResponse(
        content=report,
        headers={"Content-Type": _FHIR_CONTENT_TYPE},
    )


@router.get("/Observation/{mutation_id}", response_class=JSONResponse)
@limiter.limit(READ_LIMIT)
async def get_observation(
    mutation_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(get_current_patient),
):
    """Return a FHIR R4 Observation resource (Variant profile) for a mutation.

    Verifies that the mutation belongs to the authenticated patient's submission.
    """
    keycloak_id = token_payload.get("sub")

    mutation = (await db.execute(
        select(Mutation)
        .join(Submission)
        .join(Patient)
        .options(selectinload(Mutation.submission).selectinload(Submission.result))
        .where(
            Mutation.id == mutation_id,
            Patient.keycloak_id == keycloak_id,
        )
    )).scalar_one_or_none()

    if not mutation:
        raise not_found_error(request, "Mutation not found or access denied.")

    # An Observation fetched on its own still has to say whether a clinician
    # signed off the report it belongs to, so the result is loaded rather than
    # letting the parameter fall back to its default.
    submission = getattr(mutation, "submission", None)
    result = getattr(submission, "result", None) if submission else None
    reviewed = bool(
        qc_allows_recommendations(submission.sample_qc if submission else None)
        and result
        and getattr(result, "oncologist_reviewed", False)
        and getattr(result, "oncologist_approved", None) is True
        and getattr(result, "oncologist_reviewed_at", None) is not None
    )

    observation = build_observation(mutation, clinician_reviewed=reviewed)

    return JSONResponse(
        content=observation,
        headers={"Content-Type": _FHIR_CONTENT_TYPE},
    )
