import uuid
from datetime import datetime, UTC
from typing import Any

from sqlalchemy import String, DateTime, ForeignKey, JSON, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
import enum

from database import Base


class SubmissionStatus(str, enum.Enum):
    queued = "queued"
    processing = "processing"
    awaiting_ai = "awaiting_ai"
    complete = "complete"
    failed = "failed"


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    patient_id: Mapped[str] = mapped_column(
        ForeignKey("patients.id"), nullable=False, index=True
    )

    cancer_type: Mapped[str] = mapped_column(String(128), nullable=False)
    # Indexed: submissions are listed and polled by status, and migration 0015
    # recreates this index. Declaring it here is what keeps `alembic check`
    # agreeing with the migration.
    status: Mapped[SubmissionStatus] = mapped_column(
        SAEnum(SubmissionStatus), default=SubmissionStatus.queued, index=True
    )

    # S3/MinIO keys — never expose to client
    biopsy_s3_key: Mapped[str] = mapped_column(String(512), nullable=True)
    dna_s3_key: Mapped[str] = mapped_column(String(512), nullable=True)
    # Mate 2 of a paired-end FASTQ submission. Null for single-end reads, and
    # for VCF and BAM submissions, which have no mate. Nullable rather than
    # defaulted because "this sample had no second mate" and "this sample
    # predates the column" are different facts and only the first is knowable.
    dna_r2_s3_key: Mapped[str] = mapped_column(String(512), nullable=True)
    vcf_s3_key: Mapped[str] = mapped_column(String(512), nullable=True)

    # Celery job IDs for tracking
    pipeline_job_id: Mapped[str] = mapped_column(String(128), nullable=True)
    ai_job_id: Mapped[str] = mapped_column(String(128), nullable=True)

    # 0–100 progress percentage updated by workers for live progress bar
    progress_pct: Mapped[int] = mapped_column(default=0)

    # Set with status=failed by workers/_failure.py. Always one of the fixed
    # user-facing sentences defined there, never exception text, which can carry
    # paths, credentials or patient data. Null when the submission has not failed.
    failure_reason: Mapped[str] = mapped_column(String(255), nullable=True)

    # Sample QC verdict from services/sample_qc.py: FFPE artefact signal,
    # tumour purity, coverage. Written by the genomic worker, read by the
    # oncologist report. NULL means QC was not assessed, which is deliberately
    # distinct from a passing verdict.
    sample_qc: Mapped[Any] = mapped_column(JSON, nullable=True)

    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None))
    completed_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    patient: Mapped["Patient"] = relationship("Patient", back_populates="submissions")
    mutations: Mapped[list["Mutation"]] = relationship("Mutation", back_populates="submission")
    result: Mapped["Result"] = relationship("Result", back_populates="submission", uselist=False)
    copy_number_alterations: Mapped[list["CopyNumberAlteration"]] = relationship(
        "CopyNumberAlteration", back_populates="submission"
    )
    structural_variants: Mapped[list["StructuralVariant"]] = relationship(
        "StructuralVariant", back_populates="submission"
    )
    rnaseq_expression: Mapped[list["RnaSeqExpression"]] = relationship(
        "RnaSeqExpression", back_populates="submission"
    )
    mutation_signatures: Mapped[list["MutationSignature"]] = relationship(
        "MutationSignature", back_populates="submission"
    )
