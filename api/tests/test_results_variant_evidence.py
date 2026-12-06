"""Per-variant sequencing evidence reaches every mutation serialiser (OO-37).

`GET /api/results/{id}` already carried vaf, depth, clinvar_id and cosmic_id
on each mutation. The mutation summaries handed to the patient summary and the
oncologist report did not, so the report's genomic alterations showed no VAF
and its low-VAF warning could never fire. These tests pin the three states that
matter for each field: recorded, never recorded (None), and recorded as zero,
which must not collapse into None.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "api")):
    if _path not in sys.path:
        sys.path.insert(0, _path)


KEYS = ("vaf", "depth", "clinvar_id", "cosmic_id")

EXPECTED = {
    "p.L858R": (None, None, None, None),
    "p.R175H": (0.31, 200, "VCV000012347", "COSM10648"),
    "p.V600E": (0.0, 0, None, None),
}


@pytest.fixture
async def evidence_submission(db_session, seeded_submission):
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
    return seeded_submission


def _by_hgvs(rows: list[dict]) -> dict:
    return {
        (row.get("hgvs_notation") or row.get("hgvs")): tuple(row[k] for k in KEYS)
        for row in rows
    }


def _capture(monkeypatch, target: str) -> list[list[dict]]:
    module_name, func_name = target.rsplit(".", 1)
    module = __import__(module_name, fromlist=[func_name])
    real = getattr(module, func_name)
    seen: list[list[dict]] = []

    def wrapper(*args, **kwargs):
        seen.append(kwargs["mutation_summary"])
        return real(*args, **kwargs)

    monkeypatch.setattr(target, wrapper)
    return seen


def _stub_document(monkeypatch, name: str) -> None:
    monkeypatch.setattr(
        f"services.pdf_export.{name}",
        lambda *_a, **_k: (b"%PDF-stub", "application/pdf", ".pdf"),
    )


class TestOncologistReportGenomicAlterations:
    async def test_present_null_and_zero_values_survive(self, client, evidence_submission):
        resp = await client.get(
            f"/api/results/{evidence_submission.id}?include_oncologist_report=true"
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["generation_errors"] == []
        alterations = body["oncologist_report"]["genomic_alterations"]
        assert _by_hgvs(alterations) == EXPECTED

    async def test_low_vaf_variant_is_now_seen_by_the_report(
        self, client, db_session, seeded_submission
    ):
        from models.mutation import Mutation

        db_session.add(Mutation(
            submission_id=seeded_submission.id,
            gene="TP53",
            hgvs_notation="p.R273H",
            mutation_type="missense",
            vaf=0.02,
            depth=500,
        ))
        await db_session.commit()

        resp = await client.get(
            f"/api/results/{seeded_submission.id}?include_oncologist_report=true"
        )

        assert "Low-VAF variants detected in TP53" in resp.text


class TestReportGeneratorInputs:
    async def test_results_route_passes_evidence_to_both_generators(
        self, client, evidence_submission, monkeypatch
    ):
        patient = _capture(monkeypatch, "services.patient_summary.generate_patient_summary")
        oncologist = _capture(monkeypatch, "services.oncologist_report.generate_oncologist_report")

        resp = await client.get(
            f"/api/results/{evidence_submission.id}?include_oncologist_report=true"
        )

        assert resp.status_code == 200
        assert _by_hgvs(patient[0]) == EXPECTED
        assert _by_hgvs(oncologist[0]) == EXPECTED

    async def test_patient_letter_pdf_passes_evidence(
        self, client, evidence_submission, monkeypatch
    ):
        seen = _capture(monkeypatch, "services.patient_summary.generate_patient_summary")
        _stub_document(monkeypatch, "generate_patient_letter_document")

        resp = await client.get(f"/api/results/{evidence_submission.id}/patient-letter.pdf")

        assert resp.status_code == 200
        assert _by_hgvs(seen[0]) == EXPECTED

    async def test_oncologist_report_pdf_passes_evidence(
        self, client, evidence_submission, monkeypatch
    ):
        seen = _capture(monkeypatch, "services.oncologist_report.generate_oncologist_report")
        _stub_document(monkeypatch, "generate_oncologist_report_document")

        resp = await client.get(f"/api/results/{evidence_submission.id}/oncologist-report.pdf")

        assert resp.status_code == 200
        assert _by_hgvs(seen[0]) == EXPECTED
