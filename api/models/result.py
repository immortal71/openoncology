import uuid
from datetime import datetime, UTC
from typing import Optional

from sqlalchemy import String, DateTime, ForeignKey, Boolean, Text, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import Any

from database import Base


class Result(Base):
    __tablename__ = "results"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    submission_id: Mapped[str] = mapped_column(
        ForeignKey("submissions.id"), unique=True, nullable=False
    )

    has_targetable_mutation: Mapped[bool] = mapped_column(Boolean, default=False)
    target_gene: Mapped[str] = mapped_column(String(64), nullable=True)

    # Technical summary for clinician review
    summary_text: Mapped[str] = mapped_column(Text, nullable=True)

    # Plain-language LLM-generated explanation for the patient
    plain_language_summary: Mapped[str] = mapped_column(Text, nullable=True)

    # cBioPortal cohort frequency data (JSON array of {study_id, cancer_type, mutation_count})
    cbioportal_data: Mapped[Any] = mapped_column(JSON, nullable=True)

    # COSMIC sample count for the primary mutated gene (stored as string from worker)
    cosmic_sample_count: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # ── AI analysis enrichment results (stored as JSON blobs) ────────────────
    # Immunotherapy biomarker profile (TMB, MSI-H, HRD, POLE + candidate drugs)
    immunotherapy_profile: Mapped[Any] = mapped_column(JSON, nullable=True)

    # Dominant SBS mutational signature + treatment implication
    mutational_signature: Mapped[Any] = mapped_column(JSON, nullable=True)

    # Combination therapy suggestions (list of drug-pair recommendations)
    combination_therapy: Mapped[Any] = mapped_column(JSON, nullable=True)

    # Candidates the oncology-relevance gate withheld, as
    # [{drug_name, atc_codes, reason}]. Kept so a reviewer can audit what the
    # filter removed rather than having to trust it silently. See
    # services/oncology_atc.py.
    excluded_candidates: Mapped[Any] = mapped_column(JSON, nullable=True)

    # Which actionability table answered, and how old it was, at the moment this
    # result was produced. Stamped by the AI worker rather than read at request
    # time, because the table can change between the two and the question a
    # reader is asking is "what produced this recommendation". NULL means the
    # result predates provenance capture — not that the evidence was current.
    # See risk_analysis.md F4.
    evidence_provenance: Mapped[Any] = mapped_column(JSON, nullable=True)

    # Which scoring rules produced this recommendation (migration 0016).
    # Separate from evidence_provenance on purpose: that says which evidence
    # answered, this says what was done with it. Nullable, so a result written
    # before the column existed reads as "not recorded" rather than being
    # claimed to have run under the current rules.
    algorithm_version: Mapped[Any] = mapped_column(JSON, nullable=True)

    # S3 key for the generated PDF report
    report_pdf_s3_key: Mapped[str] = mapped_column(String(512), nullable=True)

    # Oncologist review
    oncologist_reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    oncologist_id: Mapped[str] = mapped_column(ForeignKey("oncologists.id"), nullable=True)
    oncologist_notes: Mapped[str] = mapped_column(Text, nullable=True)
    oncologist_assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    oncologist_approved: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    oncologist_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None))

    submission: Mapped["Submission"] = relationship("Submission", back_populates="result")
    repurposing_candidates: Mapped[list["RepurposingCandidate"]] = relationship(
        "RepurposingCandidate", back_populates="result"
    )
    campaign: Mapped["Campaign"] = relationship("Campaign", back_populates="result", uselist=False)
