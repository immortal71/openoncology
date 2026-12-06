"""SnpEff output is rewritten into the INFO keys the genomic parser reads.

The VCF text here is written inline and synthetic. It is shaped like SnpEff 5
output with -canon, not taken from a real sample.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from config import Settings
from services import snpeff_annotation
from workers import genomic_worker

HEADER = (
    "##fileformat=VCFv4.2\n"
    '##INFO=<ID=ANN,Number=.,Type=String,Description="Functional annotations">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tTUMOR\n"
)

KRAS_ANN = (
    "T|missense_variant|MODERATE|KRAS|ENSG00000133703|transcript|ENST00000311936.8|"
    "protein_coding|2/5|c.34G>T|p.Gly12Cys|34/1119|34/570|12/189||"
)
KRAS_G12D_ANN = (
    "A|missense_variant&splice_region_variant|MODERATE|KRAS|ENSG00000133703|transcript|"
    "ENST00000311936.8|protein_coding|2/5|c.35G>A|p.Gly12Asp|35/1119|35/570|12/189||"
)


def _convert(body: str) -> list[str]:
    return list(snpeff_annotation.convert_snpeff_lines((HEADER + body).splitlines(keepends=True)))


def _records(lines: list[str]) -> list[list[str]]:
    return [line.rstrip("\n").split("\t") for line in lines if not line.startswith("#")]


def _info(record: list[str]) -> dict:
    return dict(kv.split("=", 1) for kv in record[7].split(";") if "=" in kv)


def test_single_allele_gets_gene_protein_and_coding_change():
    lines = _convert(
        f"12\t25245350\tCOSV55497369\tC\tT\t.\tPASS\tDP=100;ANN={KRAS_ANN}\tGT:AD:DP\t0/1:70,30:100\n"
    )
    [record] = _records(lines)
    info = _info(record)
    assert info["GENE"] == "KRAS"
    assert info["HGVS_P"] == "p.Gly12Cys"
    assert info["HGVS_C"] == "c.34G>T"
    assert info["SO"] == "missense_variant"
    assert info["COSMIC_ID"] == "COSV55497369"
    assert info["DP"] == "100"
    assert any(h.startswith("##INFO=<ID=GENE") for h in lines)


def test_multi_allelic_record_is_split_with_its_own_annotation_and_counts():
    [first, second] = _records(_convert(
        f"12\t25245350\t.\tC\tT,A\t.\tPASS\tANN={KRAS_ANN},{KRAS_G12D_ANN}"
        "\tGT:AD:AF:DP\t0/1/2:60,30,10:0.30,0.10:100\n"
    ))
    assert (first[4], _info(first)["HGVS_P"]) == ("T", "p.Gly12Cys")
    assert (second[4], _info(second)["HGVS_P"]) == ("A", "p.Gly12Asp")
    assert _info(second)["SO"] == "missense_variant"
    assert first[9] == "0/1/2:60,30:0.30:100"
    assert second[9] == "0/1/2:60,10:0.10:100"
    assert "p.Gly12Asp" not in _info(first)["ANN"]


def test_unannotated_variant_is_left_without_a_gene():
    [record] = _records(_convert("1\t100\t.\tA\tG\t.\tPASS\tDP=10\n"))
    assert "GENE" not in _info(record)
    assert "CLINVAR_ID" not in _info(record)


def test_the_genomic_parser_reads_the_converted_file(tmp_path):
    out = tmp_path / "out.annotated.vcf"
    out.write_text("".join(_convert(
        f"12\t25245350\t.\tC\tT,A\t.\tPASS\tANN={KRAS_ANN},{KRAS_G12D_ANN}"
        "\tGT:AD:DP\t0/1/2:60,30,10:100\n"
    )), encoding="utf-8")
    mutations = genomic_worker._parse_and_annotate_vcf(str(out))
    assert [(m["gene"], m["hgvs_p"], m["alt"]) for m in mutations] == [
        ("KRAS", "p.Gly12Cys", "T"),
        ("KRAS", "p.Gly12Asp", "A"),
    ]
    assert mutations[0]["vaf"] == pytest.approx(30 / 90)
    assert mutations[1]["vaf"] == pytest.approx(10 / 70)


def test_command_restricts_to_canonical_transcripts():
    cmd = snpeff_annotation.build_command(
        java="java", memory="4g", jar="C:/snpEff/snpEff.jar", database="GRCh38.p14",
        input_path="in.vcf",
    )
    assert cmd[:4] == ["java", "-Xmx4g", "-jar", "C:/snpEff/snpEff.jar"]
    assert "-canon" in cmd
    assert cmd[-2:] == ["GRCh38.p14", "in.vcf"]


def test_annotate_vcf_runs_snpeff_and_converts(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, stdout, **kwargs):
        calls.append(cmd)
        stdout.write(HEADER + f"12\t25245350\t.\tC\tT\t.\tPASS\tANN={KRAS_ANN}\n")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(snpeff_annotation.subprocess, "run", fake_run)
    path = snpeff_annotation.annotate_vcf(
        str(tmp_path / "sample.vcf"), str(tmp_path), java="java", memory="2g",
        jar=str(tmp_path / "snpEff.jar"), database="GRCh38.p14", timeout_seconds=60,
    )
    assert path.endswith("sample.annotated.vcf")
    assert "GENE=KRAS" in Path(path).read_text(encoding="utf-8")
    assert calls and calls[0][-1].endswith("sample.vcf")


def test_annotate_vcf_raises_when_snpeff_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(
        snpeff_annotation.subprocess, "run",
        lambda cmd, stdout, **kw: SimpleNamespace(returncode=1, stderr="database not found"),
    )
    with pytest.raises(RuntimeError, match="SnpEff failed"):
        snpeff_annotation.annotate_vcf(
            str(tmp_path / "s.vcf"), str(tmp_path), java="java", memory="2g",
            jar=str(tmp_path / "snpEff.jar"), database="GRCh38.p14", timeout_seconds=60,
        )


def _write_vcf(tmp_path, info: str) -> str:
    path = tmp_path / "in.vcf"
    path.write_text(HEADER + f"12\t25245350\t.\tC\tT\t.\tPASS\t{info}\tGT\t0/1\n", encoding="utf-8")
    return str(path)


def test_routing_sends_only_unannotated_vcfs_to_snpeff(tmp_path, monkeypatch):
    monkeypatch.setattr(genomic_worker.settings, "allow_preannotated_vcf", True)
    monkeypatch.setattr(genomic_worker.settings, "vcf_annotator", "snpeff")
    annotated = _write_vcf(tmp_path, "GENE=KRAS;HGVS_P=p.G12C")
    unannotated = str(tmp_path / "raw.vcf")
    Path(unannotated).write_text(HEADER + "12\t25245350\t.\tC\tT\t.\tPASS\tDP=9\tGT\t0/1\n", encoding="utf-8")

    assert genomic_worker._use_preannotated_passthrough(annotated)
    assert not genomic_worker._use_local_annotator(annotated)
    assert not genomic_worker._use_preannotated_passthrough(unannotated)
    assert genomic_worker._use_local_annotator(unannotated)


def test_without_an_annotator_routing_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(genomic_worker.settings, "allow_preannotated_vcf", True)
    monkeypatch.setattr(genomic_worker.settings, "vcf_annotator", "")
    raw = _write_vcf(tmp_path, "DP=9")
    assert genomic_worker._use_preannotated_passthrough(raw)
    assert not genomic_worker._use_local_annotator(raw)


def test_pipeline_step_calls_snpeff_for_an_unannotated_vcf(tmp_path, monkeypatch):
    monkeypatch.setattr(genomic_worker.settings, "allow_preannotated_vcf", True)
    monkeypatch.setattr(genomic_worker.settings, "vcf_annotator", "snpeff")
    monkeypatch.setattr(genomic_worker.settings, "snpeff_jar", "C:/snpEff/snpEff.jar")
    raw = _write_vcf(tmp_path, "DP=9")
    seen = {}

    def fake_annotate(path, workdir, **kwargs):
        seen.update(kwargs, path=path)
        return "annotated.vcf"

    monkeypatch.setattr(genomic_worker.snpeff_annotation, "annotate_vcf", fake_annotate)
    assert genomic_worker._run_nextflow_pipeline(raw, str(tmp_path), "lung") == "annotated.vcf"
    assert seen["path"] == raw
    assert seen["jar"] == "C:/snpEff/snpEff.jar"


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"vcf_annotator": "vep"}, "VCF_ANNOTATOR"),
        ({"vcf_annotator": "snpeff"}, "SNPEFF_JAR"),
    ],
)
def test_annotator_config_is_validated(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Settings(_env_file=None, environment="test", **kwargs)


def test_annotation_source_names_database_and_transcript_rule():
    assert snpeff_annotation.annotation_source("GRCh38.p14") == "snpeff:GRCh38.p14:canonical"


def test_laptop_worker_registers_every_queue_task():
    from celery import Celery
    from workers import worker_all

    for module in ("ai_worker", "custom_drug_worker", "gdpr_worker", "genomic_worker", "notify_worker"):
        assert getattr(worker_all, module).__name__ == f"workers.{module}"
    if not isinstance(worker_all.celery_app, Celery):
        pytest.skip("another test replaced the Celery app with a stub")
    names = set(worker_all.celery_app.tasks)
    for task in (
        "workers.genomic_worker.run_genomic_pipeline",
        "workers.ai_worker.run_ai_analysis",
        "workers.genomic_worker.sweep_stale_submissions",
    ):
        assert task in names, task


def test_laptop_env_example_names_only_real_settings_and_holds_no_secrets():
    repo = Path(__file__).resolve().parents[2]
    example = (repo / "deploy" / "laptop" / "worker.env.example").read_text(encoding="utf-8")
    fields = {name.upper() for name in Settings.model_fields}
    for line in example.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        assert key in fields, key
        if key in {"SECRET_KEY", "INVITE_CODES", "DATABASE_URL", "REDIS_URL", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY"}:
            assert value == "", key
    assert "deploy/laptop/worker.env" in (repo / ".gitignore").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "inline, vcf_only, name, refused",
    [
        (False, True, "reads.fastq.gz", True),
        (False, True, "sample.vcf", False),
        (False, False, "reads.fastq.gz", False),
    ],
)
def test_intake_vcf_only_refuses_reads_in_queued_mode(monkeypatch, inline, vcf_only, name, refused):
    from routes import submit

    monkeypatch.setattr(submit.settings, "celery_inline", inline)
    monkeypatch.setattr(submit.settings, "intake_vcf_only", vcf_only)
    upload = SimpleNamespace(filename=name, size=1024)
    assert (submit._free_intake_error(upload, None) is not None) is refused
