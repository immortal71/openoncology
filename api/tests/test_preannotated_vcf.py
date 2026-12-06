"""
Pre-annotated VCF passthrough and the single-instance deployment settings.

The passthrough exists so a host without the annotation toolchain can still run
a submission, which is only acceptable if it never turns a file it cannot read
into an empty, clean-looking result and never goes unlabelled.
"""
import gzip
from pathlib import Path

import pytest

from config import Settings
from workers import genomic_worker as gw

HEADER = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
ANNOTATED = HEADER + "12\t25398284\t.\tG\tA\t99\tPASS\tGENE=KRAS;HGVS=p.G12D\n"
UNANNOTATED = HEADER + "12\t25398284\t.\tG\tA\t99\tPASS\tDP=40\n"


@pytest.fixture
def passthrough_on(monkeypatch):
    monkeypatch.setattr(gw.settings, "allow_preannotated_vcf", True)


def test_flag_defaults_to_off():
    assert Settings(_env_file=None, environment="test").allow_preannotated_vcf is False


def test_off_by_default_even_for_a_vcf(tmp_path, monkeypatch):
    monkeypatch.setattr(gw.settings, "allow_preannotated_vcf", False)
    assert gw._use_preannotated_passthrough(str(tmp_path / "x.vcf")) is False


def test_only_vcf_files_qualify(passthrough_on):
    assert gw._use_preannotated_passthrough("sample.vcf")
    assert gw._use_preannotated_passthrough("sample.VCF.GZ")
    assert not gw._use_preannotated_passthrough("reads.fastq")
    assert not gw._use_preannotated_passthrough("aligned.bam")


def test_annotated_vcf_passes_through_unchanged(tmp_path, passthrough_on):
    src = tmp_path / "case.vcf"
    src.write_text(ANNOTATED)
    out = gw._passthrough_preannotated_vcf(str(src), str(tmp_path))
    assert out.endswith("case.annotated.vcf")
    contents = Path(out).read_text()
    assert contents == ANNOTATED
    assert [m["gene"] for m in gw._parse_and_annotate_vcf(out)] == ["KRAS"]


def test_gzipped_vcf_is_decompressed(tmp_path, passthrough_on):
    src = tmp_path / "case.vcf.gz"
    with gzip.open(src, "wt") as fh:
        fh.write(ANNOTATED)
    out = gw._passthrough_preannotated_vcf(str(src), str(tmp_path))
    assert out.endswith("case.annotated.vcf")
    contents = Path(out).read_text()
    assert contents == ANNOTATED


def test_records_without_gene_annotation_are_refused(tmp_path, passthrough_on):
    src = tmp_path / "raw.vcf"
    src.write_text(UNANNOTATED)
    with pytest.raises(ValueError, match="no GENE annotation"):
        gw._passthrough_preannotated_vcf(str(src), str(tmp_path))


def test_header_only_vcf_is_not_refused(tmp_path, passthrough_on):
    src = tmp_path / "empty.vcf"
    src.write_text(HEADER)
    out = gw._passthrough_preannotated_vcf(str(src), str(tmp_path))
    assert gw._parse_and_annotate_vcf(out) == []


def test_notice_says_annotation_was_not_performed():
    assert "not performed by OpenOncology" in gw.PREANNOTATED_NOTICE


def test_unknown_storage_backend_is_refused():
    with pytest.raises(ValueError, match="STORAGE_BACKEND"):
        Settings(_env_file=None, environment="test", storage_backend="ftp")


def test_local_storage_needs_no_object_store_password():
    cfg = Settings(
        _env_file=None,
        environment="production",
        auth_mode="invite",
        invite_codes="invite-code-alpha-0001",
        secret_key="s" * 64,
        storage_backend="local",
    )
    assert cfg.storage_backend == "local"


def test_s3_storage_in_production_still_refuses_the_default_password():
    with pytest.raises(ValueError, match="MINIO_SECRET_KEY"):
        Settings(
            _env_file=None,
            environment="production",
            auth_mode="invite",
            invite_codes="invite-code-alpha-0001",
            secret_key="s" * 64,
        )
