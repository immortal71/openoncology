"""Bounded structural checks before storing a genomic upload."""

import gzip
import zlib

from fastapi import UploadFile


_MAX_PREFIX = 2 * 1024 * 1024
_FASTQ_SUFFIXES = (".fastq", ".fq", ".fastq.gz", ".fq.gz")


def _prefix(file: UploadFile, compressed: bool) -> bytes:
    file.file.seek(0)
    try:
        if compressed:
            with gzip.GzipFile(fileobj=file.file, mode="rb") as stream:
                return stream.read(_MAX_PREFIX + 1)
        return file.file.read(_MAX_PREFIX + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError("Compressed genomic file is invalid or truncated.") from exc
    finally:
        file.file.seek(0)


def _validate_vcf(prefix: bytes) -> None:
    try:
        text = prefix.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("VCF must be UTF-8 text with a valid header.") from exc

    truncated = len(prefix) > _MAX_PREFIX
    lines = text[:_MAX_PREFIX].splitlines()
    if truncated and not text[:_MAX_PREFIX].endswith(("\n", "\r")):
        lines = lines[:-1]
    if not lines or not lines[0].startswith("##fileformat=VCFv4."):
        raise ValueError("VCF is missing its fileformat header.")

    header = next((index for index, line in enumerate(lines) if line.startswith("#CHROM\t")), None)
    if header is None:
        raise ValueError("VCF is missing its #CHROM column header within the first 2 MB.")
    columns = lines[header].split("\t")
    if columns[:8] != ["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO"]:
        raise ValueError("VCF has invalid required columns.")
    if len(columns) > 8 and (columns[8] != "FORMAT" or len(columns) < 10):
        raise ValueError("VCF sample columns require FORMAT and at least one sample.")

    for line in lines[header + 1:]:
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != len(columns):
            raise ValueError("VCF variant row does not match its header columns.")
        if not fields[1].isdigit() or int(fields[1]) < 1:
            raise ValueError("VCF variant position must be a positive integer.")
        if not fields[0] or not fields[3] or fields[3] == "." or not fields[4] or fields[4] == ".":
            raise ValueError("VCF variant row is missing chromosome, REF or ALT.")
        break


def _validate_fastq(prefix: bytes) -> None:
    try:
        lines = prefix.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("FASTQ must have an ASCII read record.") from exc
    if len(lines) < 4:
        raise ValueError("FASTQ is missing its first four-line read record.")
    name, sequence, separator, quality = lines[:4]
    if not name.startswith("@") or not sequence or not separator.startswith("+"):
        raise ValueError("FASTQ has an invalid first read record.")
    if len(sequence) != len(quality) or any(ord(char) < 33 or ord(char) > 126 for char in quality):
        raise ValueError("FASTQ sequence and quality lengths do not match.")


def validate_genomic_upload(file: UploadFile) -> None:
    """Reject obvious file/content mismatches without reading the entire upload.

    Full assay QC and whole-file parsing still occur after intake. This check
    only proves that the bounded prefix has the structure expected by the
    pipeline; it does not prove sample identity, completeness or clinical use.
    """
    name = (file.filename or "").lower()
    if name.endswith((".vcf", ".vcf.gz")):
        _validate_vcf(_prefix(file, name.endswith(".gz")))
    elif name.endswith(_FASTQ_SUFFIXES):
        _validate_fastq(_prefix(file, name.endswith(".gz")))
    elif name.endswith(".bam"):
        if not _prefix(file, True).startswith(b"BAM\x01"):
            raise ValueError("BAM is missing its compressed BAM header.")
