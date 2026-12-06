from gzip import compress
from io import BytesIO

import pytest
from fastapi import UploadFile

from services.genomic_upload import validate_genomic_upload


VCF = (
    b"##fileformat=VCFv4.2\n"
    b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    b"12\t25245351\t.\tC\tA\t99\tPASS\t.\n"
)
FASTQ = b"@read-1\nACGT\n+\nIIII\n"


@pytest.mark.parametrize(
    "name,data",
    [
        ("sample.vcf", VCF),
        ("sample.vcf.gz", compress(VCF)),
        ("sample.fastq", FASTQ),
        ("sample.fastq.gz", compress(FASTQ)),
        ("sample.bam", compress(b"BAM\x01" + b"\x00" * 32)),
    ],
)
def test_valid_prefix_can_be_stored_without_losing_bytes(name, data):
    file = UploadFile(file=BytesIO(data), filename=name)
    validate_genomic_upload(file)
    assert file.file.read() == data


@pytest.mark.parametrize(
    "name,data",
    [
        ("sample.vcf", b"not a VCF"),
        ("sample.vcf", b"##fileformat=VCFv4.2\n"),
        ("sample.vcf", VCF.replace(b"25245351", b"bad-pos")),
        ("sample.vcf", VCF.replace(b"\tC\tA\t", b"\tC\t.\t")),
        ("sample.vcf.gz", b"not compressed"),
        ("sample.fastq", b"@read\nACGT\n+\nIII\n"),
        ("sample.fastq.gz", b"@read\nACGT\n+\nIIII\n"),
        ("sample.bam", compress(b"not a BAM")),
    ],
)
def test_invalid_prefix_is_rejected_and_stream_rewound(name, data):
    file = UploadFile(file=BytesIO(data), filename=name)
    with pytest.raises(ValueError):
        validate_genomic_upload(file)
    assert file.file.read() == data


async def test_route_rejects_content_before_storage(client, seeded_patient, monkeypatch):
    uploads = []

    async def capture_upload(**kwargs):
        uploads.append(kwargs)
        return "unexpected"

    monkeypatch.setattr("routes.submit.upload_encrypted_file", capture_upload)
    response = await client.post(
        "/api/submit/",
        files={
            "biopsy_file": ("report.pdf", b"%PDF-1.4", "application/pdf"),
            "dna_file": ("sample.vcf", b"not a VCF", "text/plain"),
        },
        data={"cancer_type": "Lung adenocarcinoma"},
    )
    assert response.status_code == 422
    assert uploads == []


async def test_route_rejects_invalid_second_mate_before_storing_first(client, seeded_patient, monkeypatch):
    uploads = []

    async def capture_upload(**kwargs):
        uploads.append(kwargs)
        return "unexpected"

    monkeypatch.setattr("routes.submit.upload_encrypted_file", capture_upload)
    response = await client.post(
        "/api/submit/",
        files={
            "biopsy_file": ("report.pdf", b"%PDF-1.4", "application/pdf"),
            "dna_file": ("sample_R1.fastq.gz", compress(FASTQ), "application/gzip"),
            "dna_file_r2": ("sample_R2.fastq.gz", b"not gzip", "application/gzip"),
        },
        data={"cancer_type": "Lung adenocarcinoma"},
    )
    assert response.status_code == 422
    assert uploads == []
