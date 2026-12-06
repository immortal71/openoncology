from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile

from services import storage


@pytest.mark.asyncio
async def test_upload_streams_to_local_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_use_local_storage", lambda: True)
    monkeypatch.setattr(storage.settings, "local_storage_dir", str(tmp_path))
    file = UploadFile(file=BytesIO(b"variant-data"), filename="sample.vcf")

    key = await storage.upload_encrypted_file(file, "patient-1", "dna")

    assert key.startswith("patient-1/dna/")
    assert (tmp_path / storage.settings.bucket_raw / key).read_bytes() == b"variant-data"


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["sample.vcf.gz", "sample.fastq.gz", "sample.fq.gz"])
async def test_upload_preserves_genomic_compound_suffix(tmp_path, monkeypatch, filename):
    monkeypatch.setattr(storage, "_use_local_storage", lambda: True)
    monkeypatch.setattr(storage.settings, "local_storage_dir", str(tmp_path))
    file = UploadFile(file=BytesIO(b"compressed-data"), filename=filename)

    key = await storage.upload_encrypted_file(file, "patient-1", "dna")

    assert key.endswith(filename[filename.index("."):])
    assert (tmp_path / storage.settings.bucket_raw / key).read_bytes() == b"compressed-data"


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file_before_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_use_local_storage", lambda: True)
    monkeypatch.setattr(storage.settings, "local_storage_dir", str(tmp_path))
    monkeypatch.setattr(storage, "MAX_FILE_SIZE_BYTES", 10)
    file = UploadFile(file=BytesIO(b"12345678901"), filename="sample.vcf")

    with pytest.raises(HTTPException) as error:
        await storage.upload_encrypted_file(file, "patient-1", "dna")

    assert error.value.status_code == 413
    assert not list(tmp_path.rglob("*.vcf"))


@pytest.mark.asyncio
async def test_upload_streams_to_s3_with_encryption(monkeypatch):
    calls = []

    class S3:
        def upload_fileobj(self, file, bucket, key, ExtraArgs):
            calls.append((file.read(), bucket, key, ExtraArgs))

    monkeypatch.setattr(storage, "_use_local_storage", lambda: False)
    monkeypatch.setattr(storage, "_ensure_bucket", lambda bucket: None)
    monkeypatch.setattr(storage, "_get_s3", lambda: S3())
    file = UploadFile(
        file=BytesIO(b"variant-data"),
        filename="sample.vcf",
        headers={"content-type": "text/plain"},
    )

    key = await storage.upload_encrypted_file(file, "patient-1", "dna")

    assert calls == [
        (
            b"variant-data",
            storage.settings.bucket_raw,
            key,
            {"ServerSideEncryption": "AES256", "ContentType": "text/plain"},
        )
    ]


@pytest.mark.asyncio
async def test_submit_rejects_large_second_file_before_any_upload(client, seeded_patient, monkeypatch):
    uploads = []

    async def capture_upload(**kwargs):
        uploads.append(kwargs)
        return "unexpected"

    monkeypatch.setattr("routes.submit.MAX_FILE_SIZE_BYTES", 10)
    monkeypatch.setattr("routes.submit.upload_encrypted_file", capture_upload)

    response = await client.post(
        "/api/submit/",
        headers={"Authorization": "Bearer test-token"},
        files={
            "biopsy_file": ("biopsy.pdf", b"%PDF-1.4", "application/pdf"),
            "dna_file": ("sample.vcf", b"12345678901", "text/plain"),
        },
        data={"cancer_type": "Lung adenocarcinoma"},
    )

    assert response.status_code == 413
    assert uploads == []


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["sample.csv", "sample.json", "sample.vcf.exe", "sample.gz"])
async def test_submit_rejects_genomic_names_the_pipeline_cannot_route(
    client, seeded_patient, monkeypatch, filename
):
    uploads = []

    async def capture_upload(**kwargs):
        uploads.append(kwargs)
        return "unexpected"

    monkeypatch.setattr("routes.submit.upload_encrypted_file", capture_upload)
    response = await client.post(
        "/api/submit/",
        files={
            "biopsy_file": ("report.pdf", b"%PDF-1.4", "application/pdf"),
            "dna_file": (filename, b"##fileformat=VCFv4.2\n", "text/plain"),
        },
        data={"cancer_type": "Lung adenocarcinoma"},
    )

    assert response.status_code == 422
    assert uploads == []
