"""A VCF with no variant records has nothing to assess, so it must not pass QC.

Every check in the verdict logic is a threshold on something present, so an
empty file tripped none of them and came back PASS: a sample with no data was
reported as a clean one.
"""
from services.sample_qc import run_sample_qc


def test_header_only_vcf_is_indeterminate(tmp_path):
    vcf = tmp_path / "empty.vcf"
    vcf.write_text(
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    )

    report = run_sample_qc(vcf)

    assert report.total_variants == 0
    assert report.verdict == "INDETERMINATE"
    assert any("no variant records" in r for r in report.verdict_reasons)
    assert report.actionable_recommendations


def test_zero_byte_vcf_is_indeterminate(tmp_path):
    vcf = tmp_path / "zero.vcf"
    vcf.write_text("")

    assert run_sample_qc(vcf).verdict == "INDETERMINATE"
