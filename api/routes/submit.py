"""
Submit route — receives patient biopsy PDF + DNA file, queues genomic pipeline.
"""
import asyncio
import functools
import hashlib
import hmac
import logging

from fastapi import APIRouter, UploadFile, File, Form, Depends, Request, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from config import settings, is_hardened
from database import get_db
from models.patient import Patient
from models.submission import Submission, SubmissionStatus
from services.storage import MAX_FILE_SIZE_BYTES, upload_encrypted_file
from services.sample_qc import qc_allows_recommendations
from services.genomic_upload import validate_genomic_upload
from workers.genomic_worker import run_genomic_pipeline
from workers._failure import ENQUEUE_FAILURE_REASON
from routes.auth import get_current_patient
from middleware.rate_limit import limiter, READ_LIMIT, UPLOAD_LIMIT
from schemas import SubmissionResponse, SubmissionStatusOut
from utils.http import not_found_error, validation_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/submit", tags=["submit"])

ALLOWED_BIOPSY_EXT = {"pdf", "jpg", "jpeg", "png", "txt", "doc", "docx", "rtf", "xml", "json"}
FREE_VCF_MAX_BYTES = 10 * 1024 * 1024

_FASTQ_SUFFIXES = (".fastq", ".fq", ".fastq.gz", ".fq.gz")
_DNA_SUFFIXES = (".vcf", ".vcf.gz", ".bam", *_FASTQ_SUFFIXES)


def _is_fastq_name(name: str | None) -> bool:
    """Mirrors _is_fastq_name in pipeline/main.nf. The two decide the same thing
    about the same file at different ends of the system, so they agree on the
    suffix list deliberately."""
    return (name or "").lower().endswith(_FASTQ_SUFFIXES)


def _free_intake_error(dna_file: UploadFile, dna_file_r2: UploadFile | None) -> str | None:
    if not (settings.intake_vcf_only or (settings.celery_inline and settings.allow_preannotated_vcf)):
        return None
    if not (dna_file.filename or "").lower().endswith(".vcf") or (
        dna_file_r2 is not None and dna_file_r2.filename
    ):
        kind = "pre-annotated .vcf" if settings.celery_inline else ".vcf"
        return f"This evaluation accepts one {kind} file only. FASTQ and BAM analysis is unavailable."
    if dna_file.size is not None and dna_file.size > FREE_VCF_MAX_BYTES:
        return "VCF file must be under 10MB for this evaluation."
    return None


@router.post("/", status_code=status.HTTP_202_ACCEPTED, response_model=SubmissionResponse)
@limiter.limit(UPLOAD_LIMIT)
async def submit_sample(
    request: Request,
    biopsy_file: UploadFile = File(..., description="Biopsy PDF or image"),
    dna_file: UploadFile = File(
        ...,
        description="DNA file: VCF, BAM, or mate 1 of a FASTQ pair",
    ),
    dna_file_r2: UploadFile | None = File(
        None,
        description=(
            "Mate 2 of a paired-end FASTQ sample. Omit for single-end reads, "
            "VCF or BAM. Sequencers emit paired-end reads as two files and both "
            "are needed: aligning one mate alone discards the insert-size "
            "information that places reads in repetitive regions."
        ),
    ),
    cancer_type: str = Form(..., max_length=128),
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(get_current_patient),
):
    if is_hardened(settings.environment) and not settings.case_upload_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Case intake is not enabled for this deployment.",
        )

    keycloak_id = token_payload.get("sub")
    if not isinstance(keycloak_id, str) or not keycloak_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authenticated account has no subject ID.")

    # Look up or create patient record
    patient = (await db.execute(
        select(Patient).where(Patient.keycloak_id == keycloak_id)
    )).scalar_one_or_none()

    if not patient:
        subject_hash = hmac.new(
            settings.secret_key.encode(),
            f"keycloak-subject:{keycloak_id}".encode(),
            hashlib.sha256,
        ).hexdigest()
        patient = Patient(
            keycloak_id=keycloak_id,
            email_hash=subject_hash,
            consent_research_sharing=False,
        )
        db.add(patient)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            patient = (await db.execute(
                select(Patient).where(Patient.keycloak_id == keycloak_id)
            )).scalar_one_or_none()
            if patient is None:
                raise

    # The pipeline routes by filename, so reject names it cannot process before storage.
    biopsy_ext = (biopsy_file.filename or "").split(".")[-1].lower()

    biopsy_ok = biopsy_ext in ALLOWED_BIOPSY_EXT
    dna_ok = (dna_file.filename or "").lower().endswith(_DNA_SUFFIXES)

    if not biopsy_ok:
        raise validation_error(request, "Biopsy filename must end in a supported report format.")
    if not dna_ok:
        raise validation_error(request, "Genomic filename must end in VCF, FASTQ or BAM.")

    free_intake_error = _free_intake_error(dna_file, dna_file_r2)
    if free_intake_error:
        raise validation_error(request, free_intake_error)

    # A mate 2 is only meaningful for FASTQ, and sending one alongside a VCF or a
    # BAM means the caller has misunderstood what they are uploading. Rejecting
    # is better than accepting and ignoring it, which would look like it worked.
    dna_r2_key = None
    if dna_file_r2 is not None and dna_file_r2.filename:
        r2_ok = (dna_file_r2.filename or "").lower().endswith(_DNA_SUFFIXES)
        if not r2_ok:
            raise validation_error(
                request, "Mate 2 filename must end in VCF, FASTQ or BAM."
            )
        if not _is_fastq_name(dna_file.filename) or not _is_fastq_name(dna_file_r2.filename):
            raise validation_error(
                request,
                "A second read file is only accepted for paired-end FASTQ. "
                "VCF and BAM submissions carry no mate.",
            )

    files = (biopsy_file, dna_file, dna_file_r2)
    if any(file is not None and file.size is not None and file.size > MAX_FILE_SIZE_BYTES for file in files):
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="File exceeds the 500 MB upload limit.",
        )

    try:
        validate_genomic_upload(dna_file)
        if dna_file_r2 is not None and dna_file_r2.filename:
            validate_genomic_upload(dna_file_r2)
    except ValueError as exc:
        raise validation_error(request, str(exc)) from exc

    # Upload to encrypted MinIO/S3 storage
    biopsy_key = await upload_encrypted_file(
        file=biopsy_file,
        patient_id=patient.id,
        file_type="biopsy",
    )
    dna_key = await upload_encrypted_file(
        file=dna_file,
        patient_id=patient.id,
        file_type="dna",
    )
    if dna_file_r2 is not None and dna_file_r2.filename:
        dna_r2_key = await upload_encrypted_file(
            file=dna_file_r2,
            patient_id=patient.id,
            file_type="dna",
        )

    # Create submission record
    submission = Submission(
        patient_id=patient.id,
        cancer_type=cancer_type,
        status=SubmissionStatus.queued,
        biopsy_s3_key=biopsy_key,
        dna_s3_key=dna_key,
        dna_r2_s3_key=dna_r2_key,
    )
    db.add(submission)
    await db.flush()  # get submission.id before commit
    submission_id = submission.id

    # Commit BEFORE enqueueing. The worker opens its own session and looks the
    # submission up by id, so a task that starts before this transaction commits
    # finds nothing. That was not a narrow race: with Celery eager, which is how
    # development runs when Redis is unreachable, apply_async executes inline and
    # the lookup failed every time, so no submission made in development was ever
    # processed. In production the window is small and real, and losing it is
    # silent in all three places that could have caught it.
    await db.commit()

    # Queue genomic pipeline background job
    enqueue = functools.partial(
        run_genomic_pipeline.apply_async,
        args=[submission_id, patient.id, biopsy_key, dna_key, cancer_type, dna_r2_key],
        queue="genomic",
    )
    try:
        if settings.celery_inline:
            # Inline mode executes the whole task chain inside this call. The AI step
            # starts its own event loop, which fails inside the request's running one,
            # so it runs on a worker thread, which has none.
            job = await asyncio.to_thread(enqueue)
        else:
            job = enqueue()
    except Exception as exc:
        # Inline, a failing task raises out of apply_async after recording why on
        # the submission; queued, this is the broker refusing the task. Either way
        # the row exists, so answer with its id and let the progress page show the
        # failure rather than returning a 500 that leaves the patient with nothing.
        logger.error(
            "[submit] Pipeline for submission %s did not run: %s",
            submission_id, type(exc).__name__,
        )
        await db.refresh(submission)
        if submission.status != SubmissionStatus.failed or not submission.failure_reason:
            submission.status = SubmissionStatus.failed
            submission.failure_reason = submission.failure_reason or ENQUEUE_FAILURE_REASON
            await db.commit()
        return {
            "status": SubmissionStatus.failed.value,
            "submission_id": submission_id,
            "job_id": None,
            "message": submission.failure_reason,
        }
    submission.pipeline_job_id = job.id
    await db.commit()

    return {
        "status": "queued",
        "submission_id": submission.id,
        "job_id": job.id,
        "message": "Your sample is being processed. We'll notify you when results are ready.",
    }


@router.get("/{submission_id}/status", response_model=SubmissionStatusOut)
@limiter.limit(READ_LIMIT)
async def get_submission_status(
    request: Request,
    submission_id: str,
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(get_current_patient),
):
    keycloak_id = token_payload.get("sub")
    submission = (await db.execute(
        select(Submission)
        .join(Patient)
        .where(
            Submission.id == submission_id,
            Patient.keycloak_id == keycloak_id,
        )
    )).scalar_one_or_none()

    if not submission:
        raise not_found_error(request, "Submission not found.")

    return {
        "submission_id": submission.id,
        "status": (
            SubmissionStatus.failed
            if submission.status == SubmissionStatus.complete
            and not qc_allows_recommendations(submission.sample_qc)
            else submission.status
        ),
        "cancer_type": submission.cancer_type,
        "submitted_at": submission.submitted_at,
        "completed_at": submission.completed_at,
        "progress_pct": submission.progress_pct,
        "failure_reason": (
            submission.failure_reason
            if submission.status == SubmissionStatus.failed
            else None
        ),
    }
