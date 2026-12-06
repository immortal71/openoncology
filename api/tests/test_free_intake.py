from types import SimpleNamespace

import pytest

from routes.submit import _free_intake_error


@pytest.mark.parametrize(
    ("filename", "size", "message"),
    [
        ("reads.fastq", 100, "pre-annotated .vcf"),
        ("sample.bam", 100, "pre-annotated .vcf"),
        ("sample.vcf", 10 * 1024 * 1024 + 1, "under 10MB"),
    ],
)
def test_free_inline_intake_rejects_unsupported_genomic_file(monkeypatch, filename, size, message):
    monkeypatch.setattr("routes.submit.settings.celery_inline", True)
    monkeypatch.setattr("routes.submit.settings.allow_preannotated_vcf", True)

    assert message in _free_intake_error(SimpleNamespace(filename=filename, size=size), None)


def test_free_inline_intake_accepts_small_vcf_without_mate(monkeypatch):
    monkeypatch.setattr("routes.submit.settings.celery_inline", True)
    monkeypatch.setattr("routes.submit.settings.allow_preannotated_vcf", True)

    assert _free_intake_error(SimpleNamespace(filename="sample.vcf", size=1024), None) is None


def test_free_inline_intake_rejects_mate(monkeypatch):
    monkeypatch.setattr("routes.submit.settings.celery_inline", True)
    monkeypatch.setattr("routes.submit.settings.allow_preannotated_vcf", True)

    assert "one pre-annotated .vcf" in _free_intake_error(
        SimpleNamespace(filename="sample.vcf", size=1024),
        SimpleNamespace(filename="mate.fastq"),
    )
