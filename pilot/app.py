from pathlib import Path

from fastapi import FastAPI, HTTPException
from services.sample_qc import run_sample_qc
from workers.genomic_worker import _parse_and_annotate_vcf

FIXTURES = {
    "kras-g12c": "synthetic-kras-g12c.vcf",
    "no-calls": "synthetic-zero-variant.vcf",
}
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"

app = FastAPI(
    title="OpenOncology synthetic VCF pilot",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "scope": "synthetic-vcf-pilot"}


@app.get("/pilot/cases")
def list_cases() -> dict:
    return {"cases": sorted(FIXTURES), "uploads_enabled": False}


@app.get("/pilot/cases/{case_id}")
def inspect_case(case_id: str) -> dict:
    filename = FIXTURES.get(case_id)
    if filename is None:
        raise HTTPException(status_code=404, detail="Synthetic case not found")

    path = FIXTURE_DIR / filename
    mutations = _parse_and_annotate_vcf(str(path))
    qc = run_sample_qc(path)

    return {
        "case_id": case_id,
        "fixture": filename,
        "synthetic": True,
        "research_only": True,
        "processing": {
            "vcf_parser": "repository genomic worker parser",
            "sample_qc": "repository sample QC",
            "nextflow": False,
            "drug_ranking": False,
            "patient_upload": False,
        },
        "mutation_count": len(mutations),
        "mutations": [
            {
                "gene": mutation["gene"],
                "hgvs": mutation["hgvs"],
                "filter_status": mutation["filter_status"],
                "vaf": mutation["vaf"],
                "depth": mutation["depth"],
            }
            for mutation in mutations
        ],
        "qc": {
            "verdict": qc.verdict,
            "reasons": qc.verdict_reasons,
            "total_variants": qc.total_variants,
        },
        "limitation": (
            "This fixture has invented sample measurements. VCF-level QC does not "
            "establish assay coverage or suitability for treatment decisions."
        ),
    }
