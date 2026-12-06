"""A task that crashes leaves its submission failed, with a reason the patient can read.

Before this, the genomic worker set failed with no reason (and set it before
every retry, so the page saw "failed" while a retry was still coming), the AI
worker set nothing at all and left the submission in awaiting_ai, and the
progress page polled until it gave up. These drive the real task bodies with
the failing step stubbed and a real SQLite session underneath, then read the
row back through the status route's own query path.
"""
from __future__ import annotations

import sys
import types
from contextlib import contextmanager
from datetime import datetime, timedelta, UTC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "api")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from database import Base  # noqa: E402
from models.mutation import Mutation, MutationClassification, OncoKBLevel  # noqa: E402
from models.patient import Patient  # noqa: E402
from models.submission import Submission, SubmissionStatus  # noqa: E402
import workers._failure as failure  # noqa: E402
import workers.ai_worker as ai_worker  # noqa: E402
import workers.genomic_worker as genomic_worker  # noqa: E402

_LEAKY_MESSAGE = (
    "Nextflow pipeline failed: /data/patients/jane-doe/sample.vcf "
    "postgresql://oo:hunter2@db/oo"
)


def _task_body(task):
    """The undecorated function, whether or not another test stubbed Celery."""
    run = getattr(task, "run", None)
    return getattr(run, "__func__", None) or task


def _fake_task(retries: int, max_retries: int = 2):
    """Stands in for the bound task. retry() hands back the exception, so
    `raise self.retry(exc=exc)` raises the original error, which is what Celery
    does once retries are exhausted."""
    return SimpleNamespace(
        request=SimpleNamespace(retries=retries),
        max_retries=max_retries,
        retry=lambda exc=None, **_: exc,
    )


@pytest.fixture()
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'failure.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    @contextmanager
    def _session():
        session = maker()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    fake_db_sync = types.ModuleType("workers._db_sync")
    fake_db_sync.get_sync_session = _session
    monkeypatch.setitem(sys.modules, "workers._db_sync", fake_db_sync)

    with _session() as db:
        db.add(Patient(id="pt-1", keycloak_id="kc-1", email_hash="h", country="US"))
        db.add(
            Submission(
                id="sub-1",
                patient_id="pt-1",
                cancer_type="Lung Adenocarcinoma",
                status=SubmissionStatus.queued,
            )
        )
    yield _session
    engine.dispose()


def _row(session_factory, submission_id: str = "sub-1") -> Submission:
    with session_factory() as db:
        return db.get(Submission, submission_id)


# ── Genomic worker ───────────────────────────────────────────────────────────

def _run_genomic(retries: int, monkeypatch, tmp_path):
    def _boom(*_a, **_k):
        raise RuntimeError(_LEAKY_MESSAGE)

    monkeypatch.setattr(genomic_worker, "_download_from_minio", lambda *a, **k: str(tmp_path / "in.vcf"))
    monkeypatch.setattr(genomic_worker, "_run_nextflow_pipeline", _boom)
    with pytest.raises(RuntimeError):
        _task_body(genomic_worker.run_genomic_pipeline)(
            _fake_task(retries),
            submission_id="sub-1",
            patient_id="pt-1",
            biopsy_s3_key="s3/biopsy.pdf",
            dna_s3_key="s3/dna.vcf",
            cancer_type="Lung Adenocarcinoma",
        )


def test_a_crashed_genomic_task_fails_the_submission_on_its_last_attempt(
    session_factory, monkeypatch, tmp_path
):
    _run_genomic(retries=2, monkeypatch=monkeypatch, tmp_path=tmp_path)
    row = _row(session_factory)
    assert row.status == SubmissionStatus.failed
    assert row.failure_reason == failure.GENOMIC_FAILURE_REASON


def test_a_genomic_attempt_with_a_retry_to_come_is_not_reported_failed(
    session_factory, monkeypatch, tmp_path
):
    _run_genomic(retries=0, monkeypatch=monkeypatch, tmp_path=tmp_path)
    row = _row(session_factory)
    assert row.status == SubmissionStatus.processing
    assert row.failure_reason is None


def test_the_recorded_reason_carries_nothing_from_the_exception(
    session_factory, monkeypatch, tmp_path
):
    _run_genomic(retries=2, monkeypatch=monkeypatch, tmp_path=tmp_path)
    reason = _row(session_factory).failure_reason
    for fragment in ("/data", "jane-doe", "hunter2", "postgresql", "Nextflow", "Traceback"):
        assert fragment not in reason


def test_an_inline_ai_failure_is_not_retried_or_overwritten_by_the_genomic_stage(
    session_factory, monkeypatch, tmp_path
):
    """Inline, apply_async runs the AI task inside the genomic one. Its failure
    must keep the AI stage's reason and must not rerun the genomic pipeline."""
    vcf = tmp_path / "out.vcf"
    vcf.write_text("##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n", encoding="utf-8")
    monkeypatch.setattr(genomic_worker, "_download_from_minio", lambda *a, **k: str(tmp_path / "in.vcf"))
    monkeypatch.setattr(genomic_worker, "_run_nextflow_pipeline", lambda *a, **k: str(vcf))
    monkeypatch.setattr(genomic_worker, "_upload_vcf_to_minio", lambda *a, **k: "s3/annotated.vcf")
    # The empty call set would be withheld by QC before the AI stage; this test
    # is about what happens once the AI stage runs.
    monkeypatch.setattr("services.sample_qc.qc_allows_recommendations", lambda _qc: True)

    def _inline_ai_failure(*_a, **_k):
        failure.mark_submission_failed("sub-1", failure.ANALYSIS_FAILURE_REASON)
        raise RuntimeError(_LEAKY_MESSAGE)

    fake_ai = types.ModuleType("workers.ai_worker")
    fake_ai.run_ai_analysis = MagicMock()
    fake_ai.run_ai_analysis.apply_async.side_effect = _inline_ai_failure
    monkeypatch.setitem(sys.modules, "workers.ai_worker", fake_ai)

    fake_task = _fake_task(retries=0)
    fake_task.retry = MagicMock(side_effect=AssertionError("genomic stage retried"))
    with pytest.raises(RuntimeError):
        _task_body(genomic_worker.run_genomic_pipeline)(
            fake_task,
            submission_id="sub-1",
            patient_id="pt-1",
            biopsy_s3_key="s3/biopsy.pdf",
            dna_s3_key="s3/dna.vcf",
            cancer_type="Lung Adenocarcinoma",
        )
    row = _row(session_factory)
    assert row.status == SubmissionStatus.failed
    assert row.failure_reason == failure.ANALYSIS_FAILURE_REASON


# ── AI worker ────────────────────────────────────────────────────────────────

def _run_ai(retries: int, session_factory, monkeypatch):
    with session_factory() as db:
        db.get(Submission, "sub-1").status = SubmissionStatus.awaiting_ai
        db.add(
            Mutation(
                submission_id="sub-1",
                gene="KRAS",
                hgvs_notation="p.G12C",
                classification=MutationClassification.uncertain,
                oncokb_level=OncoKBLevel.unknown,
            )
        )

    def _boom(*_a, **_k):
        raise RuntimeError(_LEAKY_MESSAGE)

    monkeypatch.setattr(ai_worker, "_run_alphamissense", _boom)
    with pytest.raises(RuntimeError):
        _task_body(ai_worker.run_ai_analysis)(
            _fake_task(retries),
            submission_id="sub-1",
            patient_id="pt-1",
            vcf_s3_key="s3/annotated.vcf",
            cancer_type="Lung Adenocarcinoma",
        )


def test_a_crashed_ai_task_fails_the_submission_instead_of_leaving_it_awaiting_ai(
    session_factory, monkeypatch
):
    _run_ai(retries=2, session_factory=session_factory, monkeypatch=monkeypatch)
    row = _row(session_factory)
    assert row.status == SubmissionStatus.failed
    assert row.failure_reason == failure.ANALYSIS_FAILURE_REASON


def test_an_ai_attempt_with_a_retry_to_come_stays_awaiting_ai(session_factory, monkeypatch):
    _run_ai(retries=1, session_factory=session_factory, monkeypatch=monkeypatch)
    assert _row(session_factory).status == SubmissionStatus.awaiting_ai


def test_a_submission_with_no_mutations_completes_instead_of_waiting(session_factory, monkeypatch):
    from models.result import Result

    with session_factory() as db:
        db.get(Submission, "sub-1").status = SubmissionStatus.awaiting_ai
    notified = []
    monkeypatch.setattr(ai_worker, "_notify_results_ready", lambda *a: notified.append(a))

    for _ in range(2):
        _task_body(ai_worker.run_ai_analysis)(
            _fake_task(retries=0),
            submission_id="sub-1",
            patient_id="pt-1",
            vcf_s3_key="s3/annotated.vcf",
            cancer_type="Lung Adenocarcinoma",
        )

    row = _row(session_factory)
    assert row.status == SubmissionStatus.complete
    assert row.completed_at is not None
    assert row.failure_reason is None
    with session_factory() as db:
        results = db.query(Result).filter(Result.submission_id == "sub-1").all()
    assert len(results) == 1
    assert results[0].has_targetable_mutation is False
    assert notified == [("sub-1", "pt-1"), ("sub-1", "pt-1")]


# ── The helper itself ────────────────────────────────────────────────────────

def test_marking_never_raises_when_the_database_is_unavailable(monkeypatch):
    @contextmanager
    def _broken():
        raise RuntimeError("db down")
        yield  # pragma: no cover

    fake_db_sync = types.ModuleType("workers._db_sync")
    fake_db_sync.get_sync_session = _broken
    monkeypatch.setitem(sys.modules, "workers._db_sync", fake_db_sync)
    failure.mark_submission_failed("sub-1", failure.GENOMIC_FAILURE_REASON)


def test_the_first_recorded_reason_survives_when_asked_not_to_overwrite(session_factory):
    failure.mark_submission_failed("sub-1", failure.ANALYSIS_FAILURE_REASON)
    failure.mark_submission_failed("sub-1", failure.GENOMIC_FAILURE_REASON, overwrite=False)
    assert _row(session_factory).failure_reason == failure.ANALYSIS_FAILURE_REASON


def test_every_reason_fits_the_column():
    for reason in (
        failure.GENOMIC_FAILURE_REASON,
        failure.ANALYSIS_FAILURE_REASON,
        failure.ENQUEUE_FAILURE_REASON,
        failure.STALE_FAILURE_REASON,
    ):
        assert len(reason) <= failure.FAILURE_REASON_MAX_LEN
        assert Submission.__table__.c.failure_reason.type.length >= len(reason)


# ── The stale sweeper ────────────────────────────────────────────────────────

def test_the_sweeper_fails_stuck_submissions_with_a_reason(session_factory):
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=7)
    with session_factory() as db:
        db.get(Submission, "sub-1").submitted_at = old
        db.add(
            Submission(
                id="sub-ai",
                patient_id="pt-1",
                cancer_type="Melanoma",
                status=SubmissionStatus.awaiting_ai,
                submitted_at=old,
            )
        )
        db.add(
            Submission(
                id="sub-fresh",
                patient_id="pt-1",
                cancer_type="Melanoma",
                status=SubmissionStatus.processing,
            )
        )

    _task_body(genomic_worker.sweep_stale_submissions)(_fake_task(retries=0))

    for sid in ("sub-1", "sub-ai"):
        row = _row(session_factory, sid)
        assert row.status == SubmissionStatus.failed
        assert row.failure_reason == failure.STALE_FAILURE_REASON
    assert _row(session_factory, "sub-fresh").status == SubmissionStatus.processing


# ── The status route ─────────────────────────────────────────────────────────

async def _seed(db_session, seeded_patient, status, reason=None):
    submission = Submission(
        patient_id=seeded_patient.id,
        cancer_type="Lung Adenocarcinoma",
        status=status,
        failure_reason=reason,
    )
    db_session.add(submission)
    await db_session.commit()
    await db_session.refresh(submission)
    return submission


@pytest.mark.asyncio
async def test_the_status_route_reports_failed_with_its_reason(client, db_session, seeded_patient):
    sub = await _seed(db_session, seeded_patient, SubmissionStatus.failed, failure.GENOMIC_FAILURE_REASON)
    resp = await client.get(f"/api/submit/{sub.id}/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    assert body["failure_reason"] == failure.GENOMIC_FAILURE_REASON


@pytest.mark.asyncio
async def test_the_status_route_hides_a_reason_on_a_submission_that_has_not_failed(
    client, db_session, seeded_patient
):
    sub = await _seed(db_session, seeded_patient, SubmissionStatus.processing, "left over")
    body = (await client.get(f"/api/submit/{sub.id}/status")).json()
    assert body["status"] == "processing"
    assert body["failure_reason"] is None


@pytest.mark.asyncio
async def test_dashboard_reports_progress_and_failed_reason_only_for_owned_submissions(
    client, db_session, seeded_patient
):
    failed = await _seed(
        db_session, seeded_patient, SubmissionStatus.failed, failure.GENOMIC_FAILURE_REASON
    )
    processing = await _seed(
        db_session, seeded_patient, SubmissionStatus.processing, "left over"
    )
    complete = await _seed(
        db_session, seeded_patient, SubmissionStatus.complete, "left over"
    )
    processing.progress_pct = 55
    other_patient = Patient(
        keycloak_id="another-user", email_hash="another-hash", country="US"
    )
    db_session.add(other_patient)
    await db_session.flush()
    await _seed(db_session, other_patient, SubmissionStatus.failed, failure.ANALYSIS_FAILURE_REASON)
    await db_session.commit()

    resp = await client.get("/api/results/dashboard/all")

    assert resp.status_code == 200
    rows = {row["submission_id"]: row for row in resp.json()}
    assert set(rows) == {failed.id, processing.id, complete.id}
    assert rows[failed.id]["failure_reason"] == failure.GENOMIC_FAILURE_REASON
    assert rows[processing.id]["failure_reason"] is None
    assert rows[complete.id]["failure_reason"] is None
    assert rows[processing.id]["progress_pct"] == 55


@pytest.mark.asyncio
async def test_the_results_route_gives_the_reason_instead_of_still_in_progress(
    client, db_session, seeded_patient
):
    sub = await _seed(db_session, seeded_patient, SubmissionStatus.failed, failure.ANALYSIS_FAILURE_REASON)
    body = (await client.get(f"/api/results/{sub.id}")).json()
    assert body["status"] == "failed"
    assert body["message"] == failure.ANALYSIS_FAILURE_REASON


# ── Submit, when the pipeline raises out of apply_async ──────────────────────

@pytest.mark.asyncio
async def test_a_pipeline_that_raises_during_submit_returns_the_failed_submission(
    client, seeded_patient, monkeypatch
):
    """Inline mode runs the chain inside the request. A failure there used to be
    a 500 with no submission id, so the patient had nothing to follow."""
    async def _fake_upload(**_kwargs):
        return "local/key"

    monkeypatch.setattr("routes.submit.upload_encrypted_file", _fake_upload)
    monkeypatch.setattr(
        "routes.submit.run_genomic_pipeline.apply_async",
        MagicMock(side_effect=RuntimeError(_LEAKY_MESSAGE)),
    )
    resp = await client.post(
        "/api/submit/",
        data={"cancer_type": "Lung Adenocarcinoma"},
        files={
            "biopsy_file": ("biopsy.pdf", b"%PDF-1.4", "application/pdf"),
            "dna_file": (
                "sample.vcf",
                b"##fileformat=VCFv4.2\n"
                b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
                b"chr12\t25245350\t.\tC\tA\t50\tPASS\t.\n",
                "text/plain",
            ),
        },
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "failed"
    assert body["message"] == failure.ENQUEUE_FAILURE_REASON
    assert "hunter2" not in resp.text

    status = (await client.get(f"/api/submit/{body['submission_id']}/status")).json()
    assert status["status"] == "failed"
    assert status["failure_reason"] == failure.ENQUEUE_FAILURE_REASON
