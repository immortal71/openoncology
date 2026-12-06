"""A stale submission must be visible as failed rather than stuck forever."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base
from models.patient import Patient
from models.submission import Submission, SubmissionStatus
from workers._failure import STALE_FAILURE_REASON
from workers.genomic_worker import sweep_stale_submissions


def test_sweeper_fails_stuck_work_and_preserves_recent_and_complete(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    now = datetime.now(UTC).replace(tzinfo=None)
    with Session(engine) as db:
        patient = Patient(keycloak_id="sweeper-patient", email_hash="sweeper-hash")
        db.add(patient)
        db.flush()
        submissions = [
            Submission(patient_id=patient.id, cancer_type="NSCLC", status=status, submitted_at=when)
            for status, when in (
                (SubmissionStatus.queued, now - timedelta(hours=7)),
                (SubmissionStatus.processing, now - timedelta(hours=7)),
                (SubmissionStatus.queued, now - timedelta(hours=1)),
                (SubmissionStatus.awaiting_ai, now - timedelta(hours=7)),
                (SubmissionStatus.complete, now - timedelta(hours=7)),
            )
        ]
        db.add_all(submissions)
        db.commit()
        ids = [submission.id for submission in submissions]

    @contextmanager
    def test_session():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr("workers._db_sync.get_sync_session", test_session)
    sweep_stale_submissions.run()

    with Session(engine) as db:
        states = [db.scalar(select(Submission.status).where(Submission.id == id)) for id in ids]
    assert states == [
        SubmissionStatus.failed,
        SubmissionStatus.failed,
        SubmissionStatus.queued,
        SubmissionStatus.failed,
        SubmissionStatus.complete,
    ]
    with Session(engine) as db:
        reasons = [db.scalar(select(Submission.failure_reason).where(Submission.id == id)) for id in ids]
    assert reasons[0] == reasons[1] == reasons[3] == STALE_FAILURE_REASON
    assert reasons[2] is None and reasons[4] is None
    engine.dispose()
