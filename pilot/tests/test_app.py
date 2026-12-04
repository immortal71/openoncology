import pytest
from fastapi import HTTPException

from pilot.app import app, inspect_case, list_cases


def test_synthetic_kras_case_runs_repository_parser_and_qc():
    body = inspect_case("kras-g12c")
    assert body["synthetic"] is True
    assert body["mutation_count"] == 1
    assert body["mutations"][0]["gene"] == "KRAS"
    assert body["mutations"][0]["hgvs"] == "p.Gly12Cys"
    assert body["qc"]["verdict"] == "PASS"
    assert body["processing"]["drug_ranking"] is False


def test_empty_synthetic_vcf_is_not_reported_as_passed():
    body = inspect_case("no-calls")
    assert body["mutation_count"] == 0
    assert body["qc"]["verdict"] == "INDETERMINATE"


def test_pilot_has_no_patient_intake():
    assert list_cases()["uploads_enabled"] is False
    assert not any(route.path.startswith("/api/submit") for route in app.routes)
    with pytest.raises(HTTPException) as error:
        inspect_case("unknown")
    assert error.value.status_code == 404
