"""Integration tests for the FastAPI route layer.

Covers:
  - GET /api/auth/me  (auth route)
  - GET /api/results/{id}  — 200 when submission exists and belongs to patient
  - GET /api/results/{id}  — 404 when submission not found
  - GET /api/results/{id}  — pending status returns processing message
  - GET /api/results/{id}  — 404 when submission belongs to different patient
  - GET /api/submit/       — 405 on GET (only POST allowed)
  - POST /api/submit/      — first authenticated upload creates an account record
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from httpx import AsyncClient


# ── /api/auth/me ──────────────────────────────────────────────────────────────

class TestAuthMe:
    async def test_returns_patient_identity(self, client: AsyncClient):
        resp = await client.get(
            "/api/auth/me",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "test-user-123"
        assert body["email"] == "patient@test.openoncology.local"
        assert body["name"] == "Test Patient"
        assert "patient" in body["roles"]

    async def test_returns_roles_list(self, client: AsyncClient):
        resp = await client.get(
            "/api/auth/me",
            headers={"Authorization": "Bearer test-token"},
        )
        assert isinstance(resp.json()["roles"], list)


# ── /api/results/{id} ────────────────────────────────────────────────────────

class TestGetResults:
    async def test_complete_submission_returns_200(
        self, client: AsyncClient, seeded_submission
    ):
        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200

    async def test_complete_submission_body_shape(
        self, client: AsyncClient, seeded_submission
    ):
        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        body = resp.json()
        assert body["submission_id"] == seeded_submission.id
        assert body["status"] == "complete"
        assert body["cancer_type"] == "Lung adenocarcinoma"
        assert body["has_targetable_mutation"] is True
        assert body["target_gene"] == "EGFR"

    async def test_mutations_list_populated(
        self, client: AsyncClient, seeded_submission
    ):
        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        body = resp.json()
        assert len(body["mutations"]) >= 1
        m = body["mutations"][0]
        assert m["gene"] == "EGFR"
        assert m["hgvs"] == "p.L858R"

    async def test_mutation_evidence_fields_are_scoped_and_nullable(
        self, client: AsyncClient, db_session, seeded_submission
    ):
        from models.mutation import Mutation

        db_session.add_all([
            Mutation(
                submission_id=seeded_submission.id,
                gene="TP53",
                hgvs_notation="p.R175H",
                mutation_type="missense",
                vaf=0.31,
                depth=200,
                clinvar_id="VCV000012347",
                cosmic_id="COSM10648",
            ),
            Mutation(
                submission_id=seeded_submission.id,
                gene="BRAF",
                hgvs_notation="p.V600E",
                mutation_type="missense",
                vaf=0.0,
                depth=0,
            ),
        ])
        await db_session.commit()

        resp = await client.get(f"/api/results/{seeded_submission.id}")

        assert resp.status_code == 200
        keys = ("vaf", "depth", "clinvar_id", "cosmic_id")
        recorded = {
            row["hgvs"]: tuple(row[field] for field in keys)
            for row in resp.json()["mutations"]
        }
        assert recorded == {
            "p.L858R": (None, None, None, None),
            "p.R175H": (0.31, 200, "VCV000012347", "COSM10648"),
            "p.V600E": (0.0, 0, None, None),
        }

    async def test_unknown_submission_returns_404(self, client: AsyncClient):
        resp = await client.get(
            "/api/results/nonexistent-id-00000",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 404
        body = resp.json()
        assert body["error"] == "not_found"
        assert "request_id" in body

    async def test_pending_submission_returns_processing_status(
        self, client: AsyncClient, db_session, seeded_patient
    ):
        from models.submission import Submission, SubmissionStatus

        sub = Submission(
            patient_id=seeded_patient.id,
            cancer_type="Breast cancer",
            status=SubmissionStatus.processing,
        )
        db_session.add(sub)
        await db_session.commit()

        resp = await client.get(
            f"/api/results/{sub.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "processing"

    async def test_qc_blocked_submission_explains_withholding(
        self, client: AsyncClient, db_session, seeded_patient
    ):
        from models.submission import Submission, SubmissionStatus

        sub = Submission(
            patient_id=seeded_patient.id,
            cancer_type="Lung adenocarcinoma",
            status=SubmissionStatus.failed,
            vcf_s3_key="stored/annotated.vcf",
            sample_qc={
                "qc_verdict": "INDETERMINATE",
                "warnings": ["No variant calls were reported."],
            },
        )
        db_session.add(sub)
        await db_session.commit()

        resp = await client.get(f"/api/results/{sub.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "failed"
        assert body["recommendation_state"] == "withheld_qc"
        assert body["sample_qc"]["qc_verdict"] == "INDETERMINATE"
        assert "No variant calls" in body["message"]
        assert body["result_id"] is None

    async def test_legacy_failed_qc_cannot_serve_candidates_or_pdf(
        self, client: AsyncClient, db_session, seeded_submission
    ):
        from models.result import Result
        from sqlalchemy import select

        seeded_submission.sample_qc = {"qc_verdict": "FAIL", "warnings": ["Unreliable sample"]}
        await db_session.commit()
        result_id = await db_session.scalar(
            select(Result.id).where(Result.submission_id == seeded_submission.id)
        )

        result = await client.get(f"/api/results/{seeded_submission.id}")
        candidates = await client.get(f"/api/repurposing/{result_id}")
        pdf = await client.get(f"/api/results/{seeded_submission.id}/oncologist-report.pdf")
        fhir = await client.get(f"/api/fhir/DiagnosticReport/{seeded_submission.id}")

        assert result.json()["recommendation_state"] == "withheld_qc"
        assert result.json()["status"] == "failed"
        assert candidates.json()["candidates"] == []
        assert candidates.json()["decision_path"] == "withheld"
        assert pdf.status_code == 409
        assert fhir.status_code == 409

    async def test_other_patients_submission_returns_404(
        self, client: AsyncClient, db_session
    ):
        """Submission owned by another patient must not be visible."""
        from models.mutation import Mutation
        from models.patient import Patient
        from models.submission import Submission, SubmissionStatus

        other = Patient(
            keycloak_id="other-user-999",
            email_hash="other-hash-999",
            country="DE",
            consent_research_sharing=False,
            data_retention_days=30,
        )
        db_session.add(other)
        await db_session.flush()

        sub = Submission(
            patient_id=other.id,
            cancer_type="Melanoma",
            status=SubmissionStatus.complete,
        )
        db_session.add(sub)
        await db_session.flush()
        db_session.add(Mutation(
            submission_id=sub.id,
            gene="BRAF",
            hgvs_notation="p.V600E",
            mutation_type="missense",
            vaf=0.35,
            depth=220,
            clinvar_id="VCV000013961",
            cosmic_id="COSM476",
        ))
        await db_session.commit()

        resp = await client.get(
            f"/api/results/{sub.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 404
        body = resp.json()
        assert body["error"] == "not_found"
        assert "request_id" in body
        assert "mutations" not in body

    async def test_custom_drug_possible_when_target_gene_set(
        self, client: AsyncClient, seeded_submission
    ):
        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        body = resp.json()
        assert body["custom_drug_possible"] is True
        # The fixture has a target gene and no ranked candidates, which is the
        # specific case custom discovery exists for, so the reason is the more
        # precise one rather than the generic "we have a target".
        assert body["custom_drug_reason"] == "no_approved_therapy_found"

    async def test_recommendation_state_reported(
        self, client: AsyncClient, seeded_submission
    ):
        """A target with no ranked drug must not look like a pending analysis."""
        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        body = resp.json()
        assert body["recommendation_state"] == "no_approved_therapy_found"
        assert body["excluded_candidates"] == []

    async def test_recommendation_state_candidates_available(
        self, client: AsyncClient, db_session, seeded_submission
    ):
        from models.repurposing import RepurposingCandidate
        from models.result import Result
        from sqlalchemy import select

        result = (await db_session.execute(
            select(Result).where(Result.submission_id == seeded_submission.id)
        )).scalar_one()
        result.excluded_candidates = [
            {
                "drug_name": "digitoxin",
                "atc_codes": ["C01AA04"],
                "reason": "not classified as an oncology therapy (WHO ATC L01/L02)",
            }
        ]
        db_session.add(RepurposingCandidate(
            result_id=result.id,
            drug_name="osimertinib",
            rank_score=0.9,
        ))
        await db_session.commit()

        resp = await client.get(
            f"/api/results/{seeded_submission.id}",
            headers={"Authorization": "Bearer test-token"},
        )
        body = resp.json()
        assert body["recommendation_state"] == "candidates_available"
        assert body["custom_drug_reason"] == "target_gene_available"
        # The gate's audit trail survives even when candidates were found, so a
        # reviewer can always check the filter did not remove a real therapy.
        assert body["excluded_candidates"][0]["drug_name"] == "digitoxin"
        assert body["excluded_candidates"][0]["atc_codes"] == ["C01AA04"]


# ── /api/submit/ ─────────────────────────────────────────────────────────────

class TestSubmitRoute:
    async def test_get_method_not_allowed(self, client: AsyncClient):
        resp = await client.get(
            "/api/submit/",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 405

    async def test_hardened_deployment_rejects_upload_before_storage(
        self, client: AsyncClient, monkeypatch
    ):
        from routes import submit

        monkeypatch.setattr(submit.settings, "environment", "staging")
        monkeypatch.setattr(submit.settings, "case_upload_enabled", False)

        async def _unexpected_upload(**kwargs):
            raise AssertionError("storage must not be reached")

        monkeypatch.setattr(submit, "upload_encrypted_file", _unexpected_upload)
        resp = await client.post(
            "/api/submit/",
            files={
                "biopsy_file": ("report.pdf", b"%PDF-1.4", "application/pdf"),
                "dna_file": ("sample.vcf", b"##fileformat=VCFv4.2\n", "text/plain"),
            },
            data={"cancer_type": "Lung adenocarcinoma"},
        )

        assert resp.status_code == 503
        assert resp.json()["detail"] == "Case intake is not enabled for this deployment."

    async def test_post_without_patient_profile_creates_one(
        self, client: AsyncClient, db_session, monkeypatch
    ):
        """An authenticated first-time uploader does not need a separate registration route."""
        import io
        from sqlalchemy import select
        from models.patient import Patient

        async def _fake_upload(**kwargs):
            return f"mock/{kwargs['file_type']}.bin"

        class _FakeJob:
            id = "first-upload-job"

        monkeypatch.setattr("routes.submit.upload_encrypted_file", _fake_upload)
        monkeypatch.setattr(
            "routes.submit.run_genomic_pipeline.apply_async",
            lambda args, queue: _FakeJob(),
        )

        resp = await client.post(
            "/api/submit/",
            headers={"Authorization": "Bearer test-token"},
            files={
                "biopsy_file": ("report.pdf", io.BytesIO(b"%PDF-1.4 test"), "application/pdf"),
                "dna_file": ("dna.vcf", io.BytesIO(b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n1\t1\t.\tA\tT\t99\tPASS\t.\n"), "text/plain"),
            },
            data={"cancer_type": "Lung adenocarcinoma"},
        )
        assert resp.status_code == 202
        patient = (await db_session.execute(
            select(Patient).where(Patient.keycloak_id == "test-user-123")
        )).scalar_one()
        assert patient.consent_research_sharing is False
        assert patient.email_hash != "patient@test.openoncology.local"

    async def test_post_with_valid_patient_returns_202(
        self, client: AsyncClient, seeded_patient, monkeypatch
    ):
        """With a seeded patient row and mocked storage + Celery, expect 202."""
        import io

        # Mock out heavy dependencies (upload_encrypted_file is async)
        async def _fake_upload(**kwargs):
            return f"mock/{kwargs['file_type']}.bin"

        monkeypatch.setattr(
            "routes.submit.upload_encrypted_file",
            _fake_upload,
        )

        class _FakeJob:
            id = "celery-job-id-test"

        monkeypatch.setattr(
            "routes.submit.run_genomic_pipeline.apply_async",
            lambda args, queue: _FakeJob(),
        )

        resp = await client.post(
            "/api/submit/",
            headers={"Authorization": "Bearer test-token"},
            files={
                "biopsy_file": ("biopsy.pdf", io.BytesIO(b"%PDF-1.4"), "application/pdf"),
                "dna_file": ("sample.vcf", io.BytesIO(b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n1\t1\t.\tA\tT\t99\tPASS\t.\n"), "text/plain"),
            },
            data={"cancer_type": "Lung adenocarcinoma"},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert "submission_id" in body

    async def test_invalid_biopsy_type_returns_422(
        self, client: AsyncClient, seeded_patient
    ):
        import io

        resp = await client.post(
            "/api/submit/",
            headers={"Authorization": "Bearer test-token"},
            files={
                "biopsy_file": ("data.exe", io.BytesIO(b"MZ"), "application/octet-stream"),
                "dna_file": ("sample.vcf", io.BytesIO(b"##VCF"), "text/plain"),
            },
            data={"cancer_type": "Melanoma"},
        )
        assert resp.status_code == 422
