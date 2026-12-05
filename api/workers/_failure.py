"""
Marks a submission failed with a short reason the patient can read.

The reason is always one of the fixed sentences below, never exception text.
Exception messages carry file paths, Nextflow stderr, connection strings and,
from a VCF, patient data, so they stay in the worker logs.
"""
import logging

logger = logging.getLogger(__name__)

FAILURE_REASON_MAX_LEN = 255

GENOMIC_FAILURE_REASON = (
    "We could not process your DNA file. Please check that it is a valid VCF, "
    "FASTQ or BAM file and submit it again."
)
ANALYSIS_FAILURE_REASON = (
    "We could not complete the drug analysis for this sample. Please submit it "
    "again, and contact support if this keeps happening."
)
ENQUEUE_FAILURE_REASON = (
    "We could not start processing your sample. Please submit it again later."
)
QC_WITHHELD_REASON = (
    "Quality control did not establish that this sample can be interpreted, so "
    "drug rankings were withheld."
)
STALE_FAILURE_REASON = (
    "Processing took too long and was stopped. Please submit your sample again."
)


def is_final_attempt(task) -> bool:
    """True when a `raise self.retry(...)` from this attempt will not retry."""
    max_retries = getattr(task, "max_retries", None)
    if max_retries is None:
        return False
    return task.request.retries >= max_retries


def mark_submission_failed(submission_id: str, reason: str, *, overwrite: bool = True) -> None:
    """
    Set the submission to failed with `reason`. Never raises: it runs while a
    task is already failing, and the original error is the one worth keeping.
    With `overwrite=False` a submission that is already failed keeps the reason
    the stage that failed first recorded.
    """
    from workers._db_sync import get_sync_session
    from models.submission import Submission, SubmissionStatus

    try:
        with get_sync_session() as db:
            submission = db.get(Submission, submission_id)
            if submission is None:
                return
            if not overwrite and submission.status == SubmissionStatus.failed:
                return
            submission.status = SubmissionStatus.failed
            submission.failure_reason = reason[:FAILURE_REASON_MAX_LEN]
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "[failure] Could not record failure for submission %s: %s",
            submission_id, type(exc).__name__,
        )
