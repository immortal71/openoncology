"""
Annotate an unannotated VCF with SnpEff, on the worker that runs the genomic task.

The genomic worker's parser reads gene and protein change from INFO keys GENE,
HGVS_P, HGVS_C and SO. SnpEff writes all of that into one ANN field instead, so
its output is rewritten here into those keys. Three properties matter:

* One transcript per variant, chosen the same way every time. SnpEff runs with
  `-canon`, so ANN only carries canonical transcripts, and the first ANN entry
  for an allele is the most severe effect on one. Which transcript defines the
  protein change is a scientific choice; it is recorded on the result as the
  annotation source so it can be reviewed and changed deliberately.
* A multi-allelic record becomes one record per ALT. INFO is per record, so a
  record left whole would give both alleles the first allele's gene and protein
  change. AD and AF in each sample column are cut down to that allele.
* Nothing is invented. A variant SnpEff could not annotate is written without
  GENE, and ClinVar IDs are not filled in, because SnpEff does not provide them.
"""
from __future__ import annotations

import gzip
import logging
import os
import subprocess

logger = logging.getLogger(__name__)

ANNOTATION_SOURCE_PREFIX = "snpeff"

_ANN_GENE = 3
_ANN_EFFECT = 1
_ANN_HGVS_C = 9
_ANN_HGVS_P = 10

_ADDED_HEADER = [
    '##INFO=<ID=GENE,Number=1,Type=String,Description="Gene symbol from the SnpEff canonical transcript">',
    '##INFO=<ID=SO,Number=1,Type=String,Description="Sequence Ontology effect from SnpEff">',
    '##INFO=<ID=HGVS_C,Number=1,Type=String,Description="Coding change from SnpEff">',
    '##INFO=<ID=HGVS_P,Number=1,Type=String,Description="Protein change from SnpEff">',
    '##INFO=<ID=COSMIC_ID,Number=1,Type=String,Description="COSMIC identifier carried from the ID column">',
]


def annotation_source(database: str) -> str:
    return f"{ANNOTATION_SOURCE_PREFIX}:{database}:canonical"


def vcf_has_gene_annotation(path: str) -> bool:
    """True when any variant record already carries GENE= in INFO."""
    opener = gzip.open if path.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            cols = line.rstrip("\n").split("\t")
            if len(cols) > 7 and any(kv.startswith("GENE=") for kv in cols[7].split(";")):
                return True
    return False


def build_command(
    *, java: str, memory: str, jar: str, database: str, input_path: str
) -> list[str]:
    return [
        java, f"-Xmx{memory}", "-jar", jar, "ann",
        "-noStats", "-noLog", "-canon",
        database, input_path,
    ]


def annotate_vcf(
    input_path: str,
    workdir: str,
    *,
    java: str,
    memory: str,
    jar: str,
    database: str,
    timeout_seconds: int,
) -> str:
    """Run SnpEff on input_path and return the path of the converted VCF."""
    output_dir = os.path.join(workdir, "results")
    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.basename(input_path)
    for suffix in (".gz", ".vcf"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
    raw_path = os.path.join(output_dir, stem + ".snpeff.vcf")
    annotated_path = os.path.join(output_dir, stem + ".annotated.vcf")

    cmd = build_command(
        java=java, memory=memory, jar=jar, database=database, input_path=input_path
    )
    with open(raw_path, "w", encoding="utf-8") as out:
        result = subprocess.run(
            cmd,
            stdout=out,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_seconds,
            cwd=os.path.dirname(jar) or None,
        )
    if result.returncode != 0:
        raise RuntimeError(f"SnpEff failed with exit code {result.returncode}: {result.stderr[-2000:]}")

    with open(raw_path, encoding="utf-8", errors="replace") as src, open(
        annotated_path, "w", encoding="utf-8"
    ) as dst:
        for line in convert_snpeff_lines(src):
            dst.write(line)
    return annotated_path


def convert_snpeff_lines(lines):
    """Yield the SnpEff VCF rewritten into the keys the genomic parser reads."""
    header_added = False
    for line in lines:
        if line.startswith("##"):
            yield line
            continue
        if line.startswith("#"):
            if not header_added:
                for h in _ADDED_HEADER:
                    yield h + "\n"
                header_added = True
            yield line
            continue
        if not line.strip():
            continue
        yield from _convert_record(line.rstrip("\n").split("\t"))


def _convert_record(cols: list[str]):
    if len(cols) < 8:
        yield "\t".join(cols) + "\n"
        return
    alts = [a for a in cols[4].split(",")]
    info_items = [kv for kv in cols[7].split(";") if kv and kv != "."]
    ann_entries = []
    kept_info = []
    for kv in info_items:
        if kv.startswith("ANN="):
            ann_entries = [e for e in kv[4:].split(",") if e]
        elif kv.split("=", 1)[0] not in {"GENE", "SO", "HGVS_C", "HGVS_P", "COSMIC_ID"}:
            kept_info.append(kv)

    cosmic = next(
        (i for i in cols[2].split(";") if i.startswith(("COSV", "COSM"))), None
    )

    for index, alt in enumerate(alts):
        allele_entries = [e for e in ann_entries if e.split("|", 1)[0] == alt]
        info = list(kept_info)
        if allele_entries:
            fields = allele_entries[0].split("|")
            gene = _field(fields, _ANN_GENE)
            effect = _field(fields, _ANN_EFFECT)
            hgvs_c = _field(fields, _ANN_HGVS_C)
            hgvs_p = _field(fields, _ANN_HGVS_P)
            if gene:
                info.append(f"GENE={gene}")
            if effect:
                info.append(f"SO={effect.split('&')[0]}")
            if hgvs_c:
                info.append(f"HGVS_C={hgvs_c}")
            if hgvs_p:
                info.append(f"HGVS_P={hgvs_p}")
            info.append("ANN=" + ",".join(allele_entries))
        else:
            logger.warning(
                "[snpeff] %s:%s %s>%s has no annotation; left without GENE",
                cols[0], cols[1], cols[3], alt,
            )
        if cosmic:
            info.append(f"COSMIC_ID={cosmic}")

        out = list(cols)
        out[4] = alt
        out[7] = ";".join(info) if info else "."
        if len(alts) > 1 and len(cols) > 9:
            out[9:] = [_split_sample(cols[8], sample, index, len(alts)) for sample in cols[9:]]
        yield "\t".join(out) + "\n"


def _field(fields: list[str], idx: int) -> str | None:
    if idx >= len(fields):
        return None
    value = fields[idx].strip()
    return value or None


def _split_sample(format_col: str, sample: str, alt_index: int, n_alts: int) -> str:
    keys = format_col.split(":")
    values = sample.split(":")
    if len(keys) != len(values):
        return sample
    out = []
    for key, value in zip(keys, values):
        parts = value.split(",")
        if key == "AD" and len(parts) == n_alts + 1:
            value = f"{parts[0]},{parts[alt_index + 1]}"
        elif key == "AF" and len(parts) == n_alts:
            value = parts[alt_index]
        out.append(value)
    return ":".join(out)
