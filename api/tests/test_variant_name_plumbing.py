"""The variant name the lab reported must reach every lookup that uses it.

`_hgvs_to_short` only understands single amino acid substitutions and stop
codes. Everything else, a deletion, an insertion, a frameshift, a splice
change, exon skipping or a fusion, came back as None, and the evidence lookup
and the indication check were then asked about a blank variant. A blank
alteration matches the first entry stored for the gene, so an EGFR exon 20
insertion was answered with the drugs for an exon 19 deletion, and the
indication check dropped every fusion drug because a blank name is not a
fusion.

Two rules are pinned here. The reported name reaches both steps unchanged, and
a name that nothing in the table recognises returns no drugs rather than
another variant's drugs.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_API_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _API_DIR.parent
for _p in (str(_API_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workers.ai_worker as w  # noqa: E402
from services import indication_gate  # noqa: E402
from services.oncokb_evidence import (  # noqa: E402
    ensure_oncokb_table_loaded,
    get_all_drugs_for_variant,
)

ensure_oncokb_table_loaded()


@pytest.fixture
def evidence_first(monkeypatch):
    monkeypatch.setattr(
        "config.settings.candidate_pool_policy", "evidence_first", raising=False
    )


def _pipeline(gene: str, hgvs: str, cancer_type: str) -> set[str]:
    """Run the three steps the reported name has to survive.

    Name resolution, the evidence-first candidate pool, then the indication
    check, in the order run_ai_analysis runs them.
    """
    variant = w._evidence_variant_name(hgvs)
    pool = w._apply_candidate_pool_policy([], gene, variant)
    kept, _dropped = indication_gate.partition_candidates(
        pool, gene, variant or "", cancer_type
    )
    return {(d.get("drug_name") or "").lower() for d in kept}


# ── the reported name survives resolution ───────────────────────────────────

@pytest.mark.parametrize(
    "hgvs,expected",
    [
        ("p.Leu858Arg", "L858R"),
        ("p.Val600Glu", "V600E"),
        ("Exon 19 deletion", "Exon 19 deletion"),
        ("Exon 20 insertion", "Exon 20 insertion"),
        ("Exon 14 skipping", "Exon 14 skipping"),
        ("p.Val559_Ile571del", "p.Val559_Ile571del"),
        ("EML4-ALK", "EML4-ALK"),
        ("CD74-ROS1", "CD74-ROS1"),
        ("p.Lys745Argfs*3", "p.Lys745Argfs*3"),
    ],
)
def test_evidence_variant_name_keeps_the_reported_name(hgvs, expected):
    assert w._evidence_variant_name(hgvs) == expected


@pytest.mark.parametrize("hgvs", ["", "   ", None])
def test_evidence_variant_name_is_none_only_when_there_is_no_name(hgvs):
    assert w._evidence_variant_name(hgvs) is None


# ── a blank or unrecognised name never borrows another variant's drugs ──────

@pytest.mark.parametrize("gene", ["EGFR", "ALK", "MET", "KIT", "ROS1"])
def test_blank_alteration_matches_nothing(gene):
    assert get_all_drugs_for_variant(gene, "") == {}


def test_blank_variant_yields_no_candidate_pool(evidence_first):
    pool = w._apply_candidate_pool_policy(
        [{"drug_name": "generic_a", "opentargets_score": 0.9}], "EGFR", None
    )
    assert pool == []


def test_unrecognised_variant_yields_no_candidate_pool(evidence_first):
    assert _pipeline("EGFR", "p.Lys745Argfs*3", "Lung adenocarcinoma") == set()


# ── the classes that used to lose their name ────────────────────────────────

def test_egfr_exon19_deletion(evidence_first):
    assert _pipeline("EGFR", "Exon 19 deletion", "Lung adenocarcinoma") == {
        "afatinib", "dacomitinib", "erlotinib", "gefitinib", "osimertinib",
    }


def test_egfr_exon20_insertion_gets_its_own_drugs(evidence_first):
    drugs = _pipeline("EGFR", "Exon 20 insertion", "Lung adenocarcinoma")
    assert "amivantamab" in drugs
    assert not drugs & {"erlotinib", "gefitinib", "osimertinib", "dacomitinib"}


def test_met_exon14_skipping_keeps_its_approved_drugs(evidence_first):
    drugs = _pipeline("MET", "Exon 14 skipping", "Lung adenocarcinoma")
    assert {"capmatinib", "tepotinib", "crizotinib"} <= drugs


def test_kit_exon11_deletion_keeps_the_whole_gist_set(evidence_first):
    drugs = _pipeline("KIT", "p.Val559_Ile571del", "Gastrointestinal stromal tumor")
    assert {"imatinib", "sunitinib", "regorafenib", "ripretinib"} <= drugs


def test_eml4_alk_fusion_survives_the_indication_check(evidence_first):
    drugs = _pipeline("ALK", "EML4-ALK", "Lung adenocarcinoma")
    assert {"alectinib", "brigatinib", "ceritinib", "crizotinib", "lorlatinib"} <= drugs


def test_cd74_ros1_fusion_survives_the_indication_check(evidence_first):
    drugs = _pipeline("ROS1", "CD74-ROS1", "Lung adenocarcinoma")
    assert {"crizotinib", "entrectinib", "lorlatinib", "repotrectinib"} <= drugs


# ── substitutions are unchanged ─────────────────────────────────────────────

def test_egfr_l858r_unchanged(evidence_first):
    assert _pipeline("EGFR", "p.Leu858Arg", "Lung adenocarcinoma") == {
        "afatinib", "dacomitinib", "erlotinib", "gefitinib", "osimertinib",
    }


def test_braf_v600e_unchanged(evidence_first):
    drugs = _pipeline("BRAF", "p.Val600Glu", "Melanoma")
    assert {"dabrafenib", "trametinib", "vemurafenib", "encorafenib"} <= drugs


# ── compound resistance reaches the patient's own variant list ──────────────

def test_compound_resistance_withholds_osimertinib_with_its_reason():
    candidates = [
        {"drug_name": "osimertinib", "oncokb_level": "LEVEL_1"},
        {"drug_name": "erlotinib", "oncokb_level": "LEVEL_1"},
        {"drug_name": "amivantamab", "oncokb_level": "LEVEL_1"},
    ]
    kept, resistant = w._partition_compound_resistance(
        candidates, "EGFR", ["Exon 19 deletion", "p.Thr790Met", "p.Cys797Ser"]
    )
    kept_names = {(d.get("drug_name") or "").lower() for d in kept}
    resistant_names = {(d.get("drug_name") or "").lower() for d in resistant}

    assert "osimertinib" in resistant_names
    assert "erlotinib" in resistant_names
    assert "osimertinib" not in kept_names
    assert "amivantamab" in kept_names
    for entry in resistant:
        assert "resistan" in (entry.get("indication_exclusion") or "").lower()
        assert "C797S" in (entry.get("indication_exclusion") or "")


def test_compound_resistance_needs_both_variants():
    candidates = [{"drug_name": "osimertinib", "oncokb_level": "LEVEL_1"}]
    kept, resistant = w._partition_compound_resistance(
        candidates, "EGFR", ["Exon 19 deletion", "p.Thr790Met"]
    )
    assert resistant == []
    assert len(kept) == 1


class TestExon20InsertionAlias:
    """A report writes "Exon 20 insertion"; the curated entry is keyed EXON20INS.

    Without the alias the string normalises to "exon20insertion", misses the
    curated entry and is answered by the dump-derived table, which still lists
    mobocertinib (withdrawn 2023) and holds neither sunvozertinib nor the
    resistance flags for the classical EGFR TKIs.
    """

    @pytest.mark.parametrize(
        "written",
        ["Exon 20 insertion", "exon 20 ins", "EXON20INS", "ex20ins", "Exon 20 Insertion"],
    )
    def test_egfr_exon20_wordings_reach_the_curated_entry(self, written):
        from services.oncokb_evidence import _get_all_drugs_for_variant_internal

        drugs, _ = _get_all_drugs_for_variant_internal("EGFR", written)
        assert drugs.get("sunvozertinib") == "LEVEL_1"
        assert drugs.get("amivantamab") == "LEVEL_1"
        assert drugs.get("osimertinib") == "LEVEL_R1"
        assert "mobocertinib" not in drugs

    def test_erbb2_exon20_wording_reaches_the_curated_entry(self):
        from services.oncokb_evidence import _get_all_drugs_for_variant_internal

        drugs, _ = _get_all_drugs_for_variant_internal("ERBB2", "Exon 20 insertion")
        assert drugs.get("trastuzumab deruxtecan") == "LEVEL_1"

    def test_no_withdrawn_drug_in_any_curated_entry(self):
        from services.oncokb_evidence import _LEVEL_TABLE

        for key, entry in _LEVEL_TABLE.items():
            assert "mobocertinib" not in entry, key
