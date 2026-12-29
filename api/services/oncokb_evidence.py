"""OncoKB variant-level evidence integration — OpenOncology

Provides drug-level OncoKB evidence for specific somatic variants.

Primary path — live OncoKB API (when ONCOKB_API_TOKEN is set):
  Calls oncokb.py for the full evidence set: Levels 1–4, resistance, novel
  variants, and tumour-type-specific evidence across thousands of entries.
  Missing Level 1/2 drugs are injected from the API response.
  Resistance entries from the curated table are always merged in afterwards
  (safety-critical: they must not be silently omitted even when using the API).

Fallback path — curated lookup table (no token, or API failure):
  Covers ~120 Level 1/2/R1 entries sufficient for demos and offline use.
  The Level 1 evidence is stable; resistance designations are pre-loaded.

Why resistance is always merged from the table even on the live path:
  - Afatinib is LEVEL_R1 for EGFR T790M — this must be surfaced even if the
    live API response omits the drug from the treatments list.
  - The table's resistance entries act as a safety floor, never a ceiling.

Drug name matching is case/space/hyphen-insensitive.

Usage:
    from services.oncokb_evidence import annotate_candidates_with_oncokb
    candidates = await annotate_candidates_with_oncokb(
        candidates, gene="EGFR", protein_change="T790M", cancer_type="NSCLC"
    )
    # Each candidate now has oncokb_level set (e.g. "LEVEL_1" or "LEVEL_R1")
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import re
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

_ONCOKB_PUBLIC_DUMP_PRIMARY_URL = os.getenv(
    "ONCOKB_PUBLIC_DUMP_URL",
    "https://www.oncokb.org/api/v1/utils/allActionableVariants.txt",
)
_ONCOKB_PUBLIC_DUMP_SECONDARY_URL = (
    "https://www.oncokb.org/api/v1/utils/allAnnotatedVariants.txt"
)
_ONCOKB_PUBLIC_DUMP_URLS: tuple[str, ...] = (
    _ONCOKB_PUBLIC_DUMP_PRIMARY_URL,
    _ONCOKB_PUBLIC_DUMP_SECONDARY_URL,
)
_ONCOKB_PUBLIC_DUMP_FALLBACK_URL = "https://www.oncokb.org/dataAccess"
_ONCOKB_PUBLIC_TIMEOUT = 10.0
_ONCOKB_CACHE_MAX_AGE_DAYS = 7

# ── Evidence provenance (risk_analysis.md F4) ─────────────────────────────────
# Which table answered, and how old it is. This used to exist only as a log
# line, so a recommendation built from the undated hardcoded table was
# indistinguishable from one built against a current OncoKB dump. That is not
# hypothetical: on 2026-08-13 every public dump URL returned 401 and the service
# served static_fallback on every call while producing recommendations normally.
#
# "static_fallback" is the degraded state. It carries no version and no date, so
# anything derived from it must say so rather than being presented as current.
PROVENANCE_FRESH_CACHE = "fresh_cache"
PROVENANCE_DOWNLOAD = "download"
PROVENANCE_STATIC_FALLBACK = "static_fallback"
PROVENANCE_STALE_CACHE = "stale_cache"
# The live per-variant OncoKB API answered for this specific lookup. Recorded
# per-call rather than in module state, because it says nothing about the table.
PROVENANCE_LIVE_API = "live_api"

_PROVENANCE_CAVEATS: dict[str, str] = {
    PROVENANCE_DOWNLOAD: "",
    PROVENANCE_FRESH_CACHE: "",
    PROVENANCE_LIVE_API: "",
    PROVENANCE_STALE_CACHE: (
        "the cached OncoKB dump is older than the freshness window and the live "
        "dump was unreachable, so actionability is dated but out of date"
    ),
    PROVENANCE_STATIC_FALLBACK: (
        "Evidence served from the built-in static table, which carries no version "
        "and no release date. The OncoKB public dump could not be reached, so this "
        "result may not reflect current actionability."
    ),
}

# The only paths that may be reported as current evidence. Anything else,
# including a path added later and not listed here, reads as not current.
_CURRENT_EVIDENCE_PATHS = frozenset(
    {PROVENANCE_DOWNLOAD, PROVENANCE_FRESH_CACHE, PROVENANCE_LIVE_API}
)

_EVIDENCE_PROVENANCE: dict[str, object] = {
    "path": PROVENANCE_STATIC_FALLBACK,
    "resolved_at": None,
    "snapshot_date": None,
    "age_days": None,
}

# Consecutive degraded resolutions. One fallback is a blip and is already
# logged at WARNING; a sustained run means the evidence source has been
# unreachable for a while and nobody noticed, which is the state that produced
# the 2026-08-13 benchmark runs (open action 4).
_CONSECUTIVE_STATIC_FALLBACKS = 0


def get_consecutive_static_fallbacks() -> int:
    return _CONSECUTIVE_STATIC_FALLBACKS


class DegradedEvidenceError(RuntimeError):
    """Raised when policy forbids answering from an evidence base of unknown currency.

    Only raised when settings.require_current_evidence is True. The default is
    False, because refusing to answer is the correct clinical posture and the
    wrong research one, and this is research-use software. See config.py.
    """

    def __init__(self, provenance: dict):
        self.provenance = provenance
        super().__init__(
            "Recommendations withheld: actionability evidence resolved to "
            f"{provenance.get('path')!r}, which is not current, and "
            "require_current_evidence is enabled. "
            f"{provenance.get('caveat') or ''}".strip()
        )


def enforce_evidence_policy() -> dict[str, object]:
    """Apply the degraded-evidence policy and return the provenance.

    Called at the point recommendations are produced rather than at import, so
    the answer reflects the table that actually served this request.
    """
    provenance = get_evidence_provenance()
    if provenance.get("is_current"):
        return provenance
    try:
        from config import settings

        required = bool(getattr(settings, "require_current_evidence", False))
    except Exception:
        # A missing or unreadable settings object must not silently disable a
        # safety policy, but it also must not take down a research run. Fail
        # open with a loud log, matching how the rest of this module degrades.
        logger.error(
            "[evidence] could not read require_current_evidence; "
            "proceeding with a degraded evidence base"
        )
        return provenance
    if required:
        raise DegradedEvidenceError(provenance)
    return provenance


def _record_evidence_provenance(path: str, cache_path: Optional[Path] = None) -> None:
    """Retain which table answered, so callers can report it (F4).

    Also tracks how many times in a row the degraded path has answered. A
    single fallback is already logged at WARNING by its caller; a sustained run
    escalates to ERROR, because the failure this is guarding against is not one
    bad resolution, it is weeks of them going unnoticed (open action 4).
    """
    global _CONSECUTIVE_STATIC_FALLBACKS
    if path == PROVENANCE_STATIC_FALLBACK:
        _CONSECUTIVE_STATIC_FALLBACKS += 1
        try:
            from config import settings

            threshold = int(getattr(settings, "degraded_evidence_alert_after", 3))
        except Exception:
            threshold = 3
        if _CONSECUTIVE_STATIC_FALLBACKS >= threshold:
            logger.error(
                "[evidence] actionability table has resolved to the undated "
                "static fallback %d times in a row. The OncoKB public dump has "
                "been unreachable for this whole run. Every recommendation "
                "produced meanwhile is built on evidence of unknown currency.",
                _CONSECUTIVE_STATIC_FALLBACKS,
            )
    else:
        _CONSECUTIVE_STATIC_FALLBACKS = 0

    snapshot: Optional[str] = None
    age_days: Optional[float] = None
    if cache_path is not None:
        try:
            modified = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=timezone.utc)
            snapshot = modified.isoformat()
            age_days = round((datetime.now(timezone.utc) - modified).total_seconds() / 86400.0, 2)
        except Exception:
            pass
    elif path == PROVENANCE_DOWNLOAD:
        snapshot = datetime.now(timezone.utc).isoformat()
        age_days = 0.0

    _EVIDENCE_PROVENANCE.update(
        {
            "path": path,
            "resolved_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_date": snapshot,
            "age_days": age_days,
        }
    )


def get_evidence_provenance() -> dict[str, object]:
    """Where the actionability table came from, and whether that is a problem.

    ``is_current`` is False whenever the answer came from the undated static
    table. A caller that shows recommendations should show this alongside them:
    "we could not check current evidence" and "current evidence says nothing"
    are clinically opposite statements.
    """
    path = str(_EVIDENCE_PROVENANCE.get("path") or PROVENANCE_STATIC_FALLBACK)
    # Whitelist, not blacklist. A path this function does not recognise must
    # read as "not current": under-claiming currency is safe, over-claiming it
    # is the hazard. An `is_current = path != static_fallback` test would have
    # silently promoted every future path to current.
    caveat = _PROVENANCE_CAVEATS.get(path, _PROVENANCE_CAVEATS[PROVENANCE_STATIC_FALLBACK])
    return {
        "path": path,
        "is_current": path in _CURRENT_EVIDENCE_PATHS,
        "snapshot_date": _EVIDENCE_PROVENANCE.get("snapshot_date"),
        "age_days": _EVIDENCE_PROVENANCE.get("age_days"),
        "resolved_at": _EVIDENCE_PROVENANCE.get("resolved_at"),
        "max_cache_age_days": _ONCOKB_CACHE_MAX_AGE_DAYS,
        "caveat": caveat,
    }


def _live_api_provenance() -> dict[str, object]:
    """Provenance for a lookup the live OncoKB API answered directly.

    The static table is still merged in as a resistance safety floor, so the
    table's own provenance is kept alongside under ``table_path``.
    """
    table = get_evidence_provenance()
    return {
        **table,
        "path": PROVENANCE_LIVE_API,
        "is_current": True,
        "caveat": "",
        "table_path": table["path"],
        "resolved_at": datetime.now(timezone.utc).isoformat(),
    }


def get_oncokb_cache_path() -> Path:
    return Path(__file__).resolve().parents[1] / "static" / "oncokb_actionable_variants_cache.txt"


def _get_oncokb_public_dump_token() -> str:
    return str(
        os.getenv("ONCOKB_PUBLIC_DUMP_TOKEN")
        or os.getenv("ONCOKB_API_TOKEN")
        or ""
    ).strip()


# ── Curated variant → drug → OncoKB level table ───────────────────────────────
# Key format: (GENE, ALTERATION_NORMALISED)
# Alteration normalisation: uppercase, remove spaces and dots.
# Drug names are lowercase for matching.
#
# Source: OncoKB actionable genes (https://www.oncokb.org/actionableGenes)
#         FDA drug labels and ESMO clinical practice guidelines
#
# RESISTANCE levels (R1, R2) are as important as sensitivity levels:
#   LEVEL_R1 = standard care resistance biomarker
#   LEVEL_R2 = investigational resistance biomarker

_LEVEL_TABLE: dict[tuple[str, str], dict[str, str]] = {
    # ── EGFR ──────────────────────────────────────────────────────────────────
    # Classic sensitising mutations (L858R, exon 19 del) — 1st/2nd/3rd gen TKI
    ("EGFR", "L858R"): {
        "osimertinib": "LEVEL_1",
        "erlotinib": "LEVEL_1",
        "gefitinib": "LEVEL_1",
        "afatinib": "LEVEL_1",
        "dacomitinib": "LEVEL_1",
    },
    ("EGFR", "E746A750DEL"): {  # exon 19 del canonical form
        "osimertinib": "LEVEL_1",
        "erlotinib": "LEVEL_1",
        "gefitinib": "LEVEL_1",
        "afatinib": "LEVEL_1",
        "dacomitinib": "LEVEL_1",
    },
    ("EGFR", "EXON19DEL"): {
        "osimertinib": "LEVEL_1",
        "erlotinib": "LEVEL_1",
        "gefitinib": "LEVEL_1",
        "afatinib": "LEVEL_1",
        "dacomitinib": "LEVEL_1",
    },
    # T790M — acquired resistance to 1st/2nd gen; Osimertinib is 3rd-gen
    ("EGFR", "T790M"): {
        "osimertinib": "LEVEL_1",
        # 1st/2nd gen TKIs are RESISTANT to T790M
        "erlotinib": "LEVEL_R1",
        "gefitinib": "LEVEL_R1",
        "afatinib": "LEVEL_R1",
        "dacomitinib": "LEVEL_R2",
    },
    # Exon 20 insertion — resistance to all classical EGFR TKIs.
    # FDA-approved agents: amivantamab (CHRYSALIS, 2021), sunvozertinib (PAPILLON, 2024).
    # Amivantamab + chemo combo (PAPILLON) also FDA-approved 2024 as 1L.
    # mobocertinib voluntarily withdrawn from US market 2023 (EXHUME-1 failed).
    ("EGFR", "EXON20INS"): {
        "sunvozertinib": "LEVEL_1",
        "amivantamab": "LEVEL_1",
        "poziotinib": "LEVEL_3A",
        "osimertinib": "LEVEL_R1",
        "erlotinib": "LEVEL_R1",
        "gefitinib": "LEVEL_R1",
        "afatinib": "LEVEL_R1",
    },
    ("EGFR", "C797S"): {
        "osimertinib": "LEVEL_R1",
    },
    # C797S in TRANS with T790M: erlotinib + osimertinib combination can overcome resistance
    # (C797S and T790M on different alleles — distinct from CIS where no good option exists)
    ("EGFR", "C797ST790MTRANS"): {
        "osimertinib": "LEVEL_2",
        "erlotinib": "LEVEL_2",
    },
    ("EGFR", "AMPLIFICATION"): {
        "cetuximab": "LEVEL_3B",
        "panitumumab": "LEVEL_3B",
        "erlotinib": "LEVEL_3B",
        "gefitinib": "LEVEL_3B",
    },
    # ── BRAF ──────────────────────────────────────────────────────────────────
    # BRAF V600E: vemurafenib (BRIM-3), dabrafenib (BREAK-3), trametinib (METRIC),
    # encorafenib+binimetinib (COLUMBUS, FDA 2018 for melanoma), encorafenib+cetuximab (BEACON CRC).
    ("BRAF", "V600E"): {
        "vemurafenib": "LEVEL_1",
        "dabrafenib": "LEVEL_1",
        "trametinib": "LEVEL_1",
        "encorafenib": "LEVEL_1",
        "binimetinib": "LEVEL_1",
    },
    ("BRAF", "V600K"): {
        "dabrafenib": "LEVEL_1",
        "trametinib": "LEVEL_1",
    },
    ("BRAF", "V600E-CRC"): {
        "encorafenib": "LEVEL_1",
        "binimetinib": "LEVEL_3A",
        "cetuximab": "LEVEL_1",
    },
    # ── NRAS ──────────────────────────────────────────────────────────────────
    ("NRAS", "Q61K"): {
        "binimetinib": "LEVEL_2",
        "cobimetinib": "LEVEL_3A",
        "trametinib": "LEVEL_3A",
    },
    ("NRAS", "Q61R"): {
        "binimetinib": "LEVEL_2",
        "cobimetinib": "LEVEL_3A",
        "trametinib": "LEVEL_3A",
    },
    ("NRAS", "Q61H"): {
        "binimetinib": "LEVEL_2",
        "cobimetinib": "LEVEL_3A",
        "trametinib": "LEVEL_3A",
    },
    ("NRAS", "Q61L"): {
        "binimetinib": "LEVEL_2",
        "cobimetinib": "LEVEL_3A",
        "trametinib": "LEVEL_3A",
    },
    ("NRAS", "Q61P"): {
        "binimetinib": "LEVEL_2",
        "cobimetinib": "LEVEL_3A",
        "trametinib": "LEVEL_3A",
    },
    # ── GNAQ ─────────────────────────────────────────────────────────────────
    ("GNAQ", "Q209L"): {
        "tebentafusp": "LEVEL_1",
    },
    # ── KRAS ──────────────────────────────────────────────────────────────────
    ("KRAS", "G12C"): {
        "sotorasib": "LEVEL_1",
        "adagrasib": "LEVEL_1",
        "cetuximab": "LEVEL_3A",   # anti-EGFR partner in CRC combinations (adagrasib+cetuximab approval withdrawn September 2026)
        "divarasib": "LEVEL_3A",   # Phase 2 data (GDC-6036), not yet FDA-approved
    },
    # ── ALK ───────────────────────────────────────────────────────────────────
    ("ALK", "EML4-ALK"): {
        "alectinib": "LEVEL_1",
        "brigatinib": "LEVEL_1",
        "crizotinib": "LEVEL_1",
        "lorlatinib": "LEVEL_1",
        "ceritinib": "LEVEL_1",
    },
    ("ALK", "FUSION"): {
        "alectinib": "LEVEL_1",
        "brigatinib": "LEVEL_1",
        "crizotinib": "LEVEL_1",
        "lorlatinib": "LEVEL_1",
        "ceritinib": "LEVEL_1",
    },
    # ALK resistance mutations to 2nd gen TKIs → Lorlatinib
    ("ALK", "G1202R"): {
        "lorlatinib": "LEVEL_1",
        "alectinib": "LEVEL_R1",
        "brigatinib": "LEVEL_R1",
    },
    # ── ROS1 ──────────────────────────────────────────────────────────────────
    ("ROS1", "FUSION"): {
        "crizotinib": "LEVEL_1",
        "entrectinib": "LEVEL_1",
        "lorlatinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",
        "taletrectinib": "LEVEL_1",   # Nektumb; FDA Jul 2024, TRUST-II (ROS1+ NSCLC, TKI-naive & post-crizotinib)
    },
    ("ROS1", "CD74-ROS1"): {
        "crizotinib": "LEVEL_1",
        "entrectinib": "LEVEL_1",
        "lorlatinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",
        "taletrectinib": "LEVEL_1",   # most common ROS1 partner in NSCLC; TRUST-II enrolled CD74-ROS1
    },
    # ROS1 solvent-front resistance mutation (mirrors ALK G1202R)
    # Crizotinib and entrectinib lose activity; lorlatinib, repotrectinib and taletrectinib retain it.
    ("ROS1", "G2032R"): {
        "lorlatinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",
        "taletrectinib": "LEVEL_1",   # TRUST-II maintained activity against G2032R (solvent-front)
        "crizotinib": "LEVEL_R1",
        "entrectinib": "LEVEL_R1",
    },
    # ── RET ───────────────────────────────────────────────────────────────────
    ("RET", "FUSION"): {
        "selpercatinib": "LEVEL_1",
        "pralsetinib": "LEVEL_1",
        "vandetanib": "LEVEL_2",
        "cabozantinib": "LEVEL_2",
    },
    ("RET", "KIF5B-RET"): {
        "selpercatinib": "LEVEL_1",
        "pralsetinib": "LEVEL_1",
        "vandetanib": "LEVEL_2",
        "cabozantinib": "LEVEL_2",
    },
    ("RET", "M918T"): {
        "selpercatinib": "LEVEL_1",
        "vandetanib": "LEVEL_1",
        "cabozantinib": "LEVEL_1",   # FDA-approved for progressive MTC (2012, EXAM trial)
    },
    # ── MET ───────────────────────────────────────────────────────────────────
    ("MET", "EXON14SKIP"): {
        "capmatinib": "LEVEL_1",
        "tepotinib": "LEVEL_1",
        "crizotinib": "LEVEL_2",
    },
    ("MET", "AMPLIFICATION"): {
        "capmatinib": "LEVEL_2",    # SAVANNAH / GEOMETRY data: activity in acquired EGFR-TKI resistance
        "tepotinib": "LEVEL_2",     # INSIGHT-2: osimertinib + tepotinib for MET-amp acquired resistance
        "crizotinib": "LEVEL_3A",
    },
    # ── ERBB2 / HER2 ──────────────────────────────────────────────────────────
    ("ERBB2", "AMPLIFICATION"): {
        "trastuzumab": "LEVEL_1",
        "trastuzumab deruxtecan": "LEVEL_1",
        "pertuzumab": "LEVEL_1",
        "tucatinib": "LEVEL_1",
        "lapatinib": "LEVEL_1",
        "neratinib": "LEVEL_1",
        "ado-trastuzumab emtansine": "LEVEL_1",
        "t-dm1": "LEVEL_1",
    },
    # HER2 Exon 20 insertion NSCLC: T-DXd FDA-approved 2022 (DESTINY-Lung02, ORR 58%).
    # Zongertinib FDA-approved Jan 2025 (BEAMION LUNG-1). Neratinib+paclitaxel investigational.
    ("ERBB2", "EXON20INS"): {
        "trastuzumab deruxtecan": "LEVEL_1",
        "zongertinib": "LEVEL_1",
        "poziotinib": "LEVEL_3A",
        # mobocertinib voluntarily withdrawn from US market 2023 (EXHUME-1 failed).
    },
    ("ERBB2", "L755S"): {
        "trastuzumab deruxtecan": "LEVEL_1",  # DESTINY-Lung02 covers HER2 mutations incl. L755
        "neratinib": "LEVEL_3A",
    },
    # HER2 kinase domain mutations (NSCLC) — T-DXd and zongertinib are pan-HER2-mutation agents.
    ("ERBB2", "L755P"): {"trastuzumab deruxtecan": "LEVEL_1", "zongertinib": "LEVEL_1"},
    ("ERBB2", "L755M"): {"trastuzumab deruxtecan": "LEVEL_1", "zongertinib": "LEVEL_1"},
    ("ERBB2", "S310F"): {"trastuzumab deruxtecan": "LEVEL_1", "zongertinib": "LEVEL_1"},
    ("ERBB2", "Y772DUP"): {"trastuzumab deruxtecan": "LEVEL_1"},
    ("ERBB2", "G776V"): {"trastuzumab deruxtecan": "LEVEL_1", "zongertinib": "LEVEL_1"},
    # HER2 MUTATION catch-all — for any HER2-activating mutation not in the specific list.
    # T-DXd (DESTINY-Lung02 ORR 58%) and zongertinib (BEAMION LUNG-1) have broad mutation coverage.
    ("ERBB2", "MUTATION"): {
        "trastuzumab deruxtecan": "LEVEL_1",
        "zongertinib": "LEVEL_1",
        "neratinib": "LEVEL_2",
        "afatinib": "LEVEL_2",
    },
    # ── PIK3CA ────────────────────────────────────────────────────────────────
    ("PIK3CA", "E545K"): {
        "alpelisib": "LEVEL_1",
        "inavolisib": "LEVEL_1",
        "capivasertib": "LEVEL_1",      # CAPItello-291 covers all PIK3CA hotspots
        "copanlisib": "LEVEL_3A",
    },
    ("PIK3CA", "H1047R"): {
        "alpelisib": "LEVEL_1",
        "inavolisib": "LEVEL_1",
        "capivasertib": "LEVEL_1",      # CAPItello-291: FDA-approved for PIK3CA/AKT1/PTEN-altered HR+/HER2- mBC
        "fulvestrant": "LEVEL_2",
        "copanlisib": "LEVEL_3A",
    },
    ("PIK3CA", "E542K"): {
        "alpelisib": "LEVEL_1",
        "inavolisib": "LEVEL_1",    # INAVO120 trial (2024); covers E542K
        "capivasertib": "LEVEL_1",  # CAPItello-291 covers any PIK3CA/AKT1/PTEN mutation
        "fulvestrant": "LEVEL_2",
    },
    # PIK3CA Q546K/E — SOLAR-1 included; capivasertib CAPItello-291 covers all PIK3CA mutations.
    ("PIK3CA", "Q546K"): {
        "alpelisib": "LEVEL_1",
        "inavolisib": "LEVEL_1",
        "capivasertib": "LEVEL_1",
        "fulvestrant": "LEVEL_2",
    },
    ("PIK3CA", "Q546E"): {
        "alpelisib": "LEVEL_1",
        "inavolisib": "LEVEL_1",
        "capivasertib": "LEVEL_1",
        "fulvestrant": "LEVEL_2",
    },
    ("PIK3CA", "N345K"): {
        "inavolisib": "LEVEL_1",
        "alpelisib": "LEVEL_2",
        "capivasertib": "LEVEL_1",
    },
    ("PIK3CA", "R88Q"): {
        "capivasertib": "LEVEL_1",  # CAPItello-291 includes R88Q
        "inavolisib": "LEVEL_1",
        "alpelisib": "LEVEL_2",
    },
    # AKT1 E17K: capivasertib FDA-approved (CAPItello-291, covers AKT1-altered HR+/HER2- mBC).
    # Ipatasertib (IPATunity trials) investigational LEVEL_2.
    ("AKT1", "E17K"): {
        "capivasertib": "LEVEL_1",
        "ipatasertib": "LEVEL_2",
        "alpelisib": "LEVEL_3A",
    },
    # ── IDH1 ──────────────────────────────────────────────────────────────────
    ("IDH1", "R132H"): {
        "ivosidenib": "LEVEL_1",
        "vorasidenib": "LEVEL_1",
        "olutasidenib": "LEVEL_1",
    },
    ("IDH1", "R132C"): {
        "ivosidenib": "LEVEL_1",
        "vorasidenib": "LEVEL_1",   # INDIGO trial covers R132C
        "olutasidenib": "LEVEL_1",
    },
    # ── IDH2 ──────────────────────────────────────────────────────────────────
    ("IDH2", "R140Q"): {
        "enasidenib": "LEVEL_1",
        "azacitidine": "LEVEL_2",
    },
    ("IDH2", "R172K"): {
        "enasidenib": "LEVEL_1",
        "vorasidenib": "LEVEL_1",   # INDIGO trial covers IDH2 R172K
    },
    # ── FLT3 ──────────────────────────────────────────────────────────────────
    ("FLT3", "ITD"): {
        "midostaurin": "LEVEL_1",
        "quizartinib": "LEVEL_1",
        "gilteritinib": "LEVEL_1",
    },
    ("FLT3", "D835Y"): {
        "gilteritinib": "LEVEL_1",
        "quizartinib": "LEVEL_R1",  # resistance mutation
    },
    # ── ABL1 ──────────────────────────────────────────────────────────────────
    ("ABL1", "BCR-ABL1"): {
        "imatinib": "LEVEL_1",
        "dasatinib": "LEVEL_1",
        "nilotinib": "LEVEL_1",
        "bosutinib": "LEVEL_1",
        "ponatinib": "LEVEL_1",
    },
    ("ABL1", "T315I"): {
        "ponatinib": "LEVEL_1",
        "asciminib": "LEVEL_1",
        "imatinib": "LEVEL_R1",
        "dasatinib": "LEVEL_R1",
        "nilotinib": "LEVEL_R1",
    },
    # ── KIT ───────────────────────────────────────────────────────────────────
    ("KIT", "EXON11DEL"): {
        "imatinib": "LEVEL_1",
        "sunitinib": "LEVEL_1",
        "regorafenib": "LEVEL_1",
        "ripretinib": "LEVEL_1",
    },
    ("KIT", "EXON11MUT"): {
        "imatinib": "LEVEL_1",
        "sunitinib": "LEVEL_1",
    },
    ("KIT", "D816V"): {
        "avapritinib": "LEVEL_1",
        "midostaurin": "LEVEL_1",
        "imatinib": "LEVEL_R1",
        "sunitinib": "LEVEL_R1",
    },
    # ── PDGFRA ────────────────────────────────────────────────────────────────
    ("PDGFRA", "D842V"): {
        "avapritinib": "LEVEL_1",
        "imatinib": "LEVEL_R1",
    },
    # ── FGFR ──────────────────────────────────────────────────────────────────
    ("FGFR2", "FUSION"): {
        "pemigatinib": "LEVEL_1",
        "futibatinib": "LEVEL_1",
        "infigratinib": "LEVEL_3B",
    },
    ("FGFR3", "S249C"): {
        "erdafitinib": "LEVEL_1",
    },
    ("FGFR3", "FUSION"): {
        "erdafitinib": "LEVEL_1",
        "pemigatinib": "LEVEL_2",
        "infigratinib": "LEVEL_3B",  # BLC2001 ph2 (FGFR3-altered UC); withdrawn US Aug 2023 (commercial, not safety)
    },
    # ── NTRK ──────────────────────────────────────────────────────────────────
    ("NTRK1", "FUSION"): {
        "larotrectinib": "LEVEL_1",
        "entrectinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",   # Augtyro; FDA Nov 2023, TRIDENT-1; NTRK1/2/3 fusion+ solid tumors (adults & peds ≥12 y)
    },
    ("NTRK2", "FUSION"): {
        "larotrectinib": "LEVEL_1",
        "entrectinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",   # Augtyro; FDA Nov 2023, TRIDENT-1
    },
    ("NTRK3", "FUSION"): {
        "larotrectinib": "LEVEL_1",
        "entrectinib": "LEVEL_1",
        "repotrectinib": "LEVEL_1",   # Augtyro; FDA Nov 2023, TRIDENT-1
    },
    # ── BRCA ──────────────────────────────────────────────────────────────────
    ("BRCA1", "PATHOGENIC"): {
        "olaparib": "LEVEL_1",
        "niraparib": "LEVEL_1",
        "rucaparib": "LEVEL_1",
        "talazoparib": "LEVEL_1",
    },
    ("BRCA2", "PATHOGENIC"): {
        "olaparib": "LEVEL_1",
        "niraparib": "LEVEL_1",
        "rucaparib": "LEVEL_1",
        "talazoparib": "LEVEL_1",
    },
    # ── ESR1 ──────────────────────────────────────────────────────────────────
    ("ESR1", "D538G"): {
        "elacestrant": "LEVEL_1",
        "fulvestrant": "LEVEL_2",
        "alpelisib": "LEVEL_3A",        # PI3K/AKT co-targeting in ESR1-mut ER+ breast cancer
        "tamoxifen": "LEVEL_R1",
    },
    ("ESR1", "Y537S"): {
        "elacestrant": "LEVEL_1",
        "fulvestrant": "LEVEL_2",
    },
    # ── EZH2 ──────────────────────────────────────────────────────────────────
    # Tazemetostat (Tazverik) FDA-approved 2020 for relapsed/refractory FL with
    # EZH2 activating mutations (SYMPHONY trial). LEVEL_1 for FL; LEVEL_2 for other.
    ("EZH2", "Y646N"): {
        "tazemetostat": "LEVEL_3B",
    },
    # ── AR ────────────────────────────────────────────────────────────────────
    ("AR", "AMPLIFICATION"): {
        "enzalutamide": "LEVEL_1",
        "abiraterone": "LEVEL_1",
        "darolutamide": "LEVEL_1",
    },
    # ── ATM ───────────────────────────────────────────────────────────────────
    # ATM pathogenic variants: olaparib FDA-approved for mCRPC with HRR mutations
    # (PROfound 2020, L1). Rucaparib also approved for CRPC. Level 2 for other solid tumours.
    ("ATM", "PATHOGENIC"): {
        "olaparib": "LEVEL_1",
        "rucaparib": "LEVEL_1",
        "niraparib": "LEVEL_3A",
    },
    # ── CD79B ─────────────────────────────────────────────────────────────────
    ("CD79B", "Y196C"): {
        "ibrutinib": "LEVEL_2",
        "zanubrutinib": "LEVEL_2",
        "acalabrutinib": "LEVEL_3A",
    },
    ("CD79B", "Y196H"): {
        "ibrutinib": "LEVEL_2",
        "zanubrutinib": "LEVEL_2",
    },
    # ── FGFR2 amplification (separate from fusions) ───────────────────────────
    ("FGFR2", "AMPLIFICATION"): {
        "pemigatinib": "LEVEL_3A",
        "futibatinib": "LEVEL_3A",
        "erdafitinib": "LEVEL_3B",
    },
    # ── TMB/MSI/HRD — agnostic ────────────────────────────────────────────────
    ("TMB", "TMB-HIGH"): {
        "pembrolizumab": "LEVEL_1",
    },
    ("MLH1", "MSI-H"): {
        "pembrolizumab": "LEVEL_1",
        "dostarlimab": "LEVEL_1",
        "nivolumab": "LEVEL_1",
    },
    ("MLH1", "LOSSOFEXPRESSION"): {
        "pembrolizumab": "LEVEL_1",
        "dostarlimab": "LEVEL_1",
        "nivolumab": "LEVEL_1",
    },
    ("MSH2", "MSI-H"): {
        "pembrolizumab": "LEVEL_1",
        "dostarlimab": "LEVEL_1",
    },
    ("MSH6", "MSI-H"): {
        "pembrolizumab": "LEVEL_1",
        "dostarlimab": "LEVEL_1",
    },
    ("PMS2", "MSI-H"): {
        "pembrolizumab": "LEVEL_1",
        "dostarlimab": "LEVEL_1",
    },
    # ── NPM1 ──────────────────────────────────────────────────────────────────
    ("NPM1", "W288FS"): {
        "venetoclax": "LEVEL_2",
        "azacitidine": "LEVEL_2",
    },
    ("NPM1", "INSERTIONTYPEB"): {
        "midostaurin": "LEVEL_1",
        "venetoclax": "LEVEL_2",
        "azacitidine": "LEVEL_2",
    },
    # ── KMT2A (MLL) rearrangements — AML ─────────────────────────────────────
    # Revumenib (Revuforj): FDA approved Dec 2023 (AUGMENT-101) for relapsed/refractory
    # AML with KMT2A rearrangement. Menin inhibitor; inhibits menin-KMT2A oncogenic complex.
    ("KMT2A", "REARRANGEMENT"): {
        "revumenib": "LEVEL_1",
        "venetoclax": "LEVEL_2",    # venetoclax+azacitidine has broad R/R AML activity
    },
    ("KMT2A", "FUSION"): {
        "revumenib": "LEVEL_1",
        "venetoclax": "LEVEL_2",
    },
    # ── JAK2 ──────────────────────────────────────────────────────────────────
    # JAK2 V617F drives myeloproliferative neoplasms; ruxolitinib + fedratinib
    # are both FDA-approved for MF; pacritinib also approved for cytopenic MF.
    ("JAK2", "V617F"): {
        "ruxolitinib": "LEVEL_1",
        "fedratinib": "LEVEL_1",
        "pacritinib": "LEVEL_1",
    },
    # ── IDH1 AML/cholangio context — full approval set ────────────────────────
    # (GLIOMA overrides vorasidenib as L1; ivosidenib stays L1 for AML/CCA)
    ("IDH1", "R132S"): {
        "ivosidenib": "LEVEL_1",
    },
    # ── IDH2 AML — both approved inhibitors ───────────────────────────────────
    ("IDH2", "R172S"): {
        "enasidenib": "LEVEL_1",
    },
    # ── CALR — MPN ────────────────────────────────────────────────────────────
    # CALR exon 9 mutations drive JAK–STAT signalling; ruxolitinib has evidence.
    ("CALR", "EXON9DEL"): {
        "ruxolitinib": "LEVEL_1",
        "fedratinib": "LEVEL_2",
        "pacritinib": "LEVEL_2",
    },
    # ── KIT GIST — exon 9 amplification (sunitinib preferred after imatinib) ──
    ("KIT", "EXON9MUT"): {
        "sunitinib": "LEVEL_1",
        "imatinib": "LEVEL_1",
        "regorafenib": "LEVEL_2",
    },
    # ── PDGFRB — systemic mastocytosis / CMML ─────────────────────────────────
    ("PDGFRB", "FUSION"): {
        "imatinib": "LEVEL_1",
        "dasatinib": "LEVEL_2",
    },
    # ── NTRK2 / NTRK3 already present; NTRK pan-tumour reconfirm ─────────────
    # (see NTRK1/2/3 FUSION entries above)

    # ── EGFR uncommon activating mutations (exon 18 G719X, exon 21 L861Q, exon 20 S768I) ──
    # Afatinib has FDA approval for G719X, L861Q, S768I (LUX-Lung 2/3/6 analysis).
    # Osimertinib also active (FLAURA data + tumour-agnostic activity).
    ("EGFR", "G719A"): {"afatinib": "LEVEL_2", "osimertinib": "LEVEL_2", "erlotinib": "LEVEL_3A", "gefitinib": "LEVEL_3A"},
    ("EGFR", "G719S"): {"afatinib": "LEVEL_2", "osimertinib": "LEVEL_2", "erlotinib": "LEVEL_3A"},
    ("EGFR", "G719C"): {"afatinib": "LEVEL_2", "osimertinib": "LEVEL_2", "erlotinib": "LEVEL_3A"},
    ("EGFR", "L861Q"): {"afatinib": "LEVEL_2", "osimertinib": "LEVEL_2", "erlotinib": "LEVEL_3A"},
    ("EGFR", "S768I"): {"afatinib": "LEVEL_2", "osimertinib": "LEVEL_2"},

    # ── Additional FLT3 TKD point mutations ───────────────────────────────────
    # Gilteritinib active against all D835 substitutions (ADMIRAL trial).
    # Quizartinib is specifically RESISTANT to D835 mutations (LEVEL_R1).
    ("FLT3", "D835V"): {"gilteritinib": "LEVEL_1", "quizartinib": "LEVEL_R1"},
    ("FLT3", "D835H"): {"gilteritinib": "LEVEL_1", "quizartinib": "LEVEL_R1"},
    ("FLT3", "D835E"): {"gilteritinib": "LEVEL_1", "quizartinib": "LEVEL_R1"},
    ("FLT3", "Y842C"): {"gilteritinib": "LEVEL_1"},
    ("FLT3", "Y842H"): {"gilteritinib": "LEVEL_1"},

    # ── Additional IDH1 mutations (all yield IDH1 inhibitor sensitivity) ──────
    # INDIGO trial (2023) enrolled IDH1 R132C/H/L/G/S — vorasidenib L1 for low-grade glioma.
    ("IDH1", "R132L"): {"ivosidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH1", "R132G"): {"ivosidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH1", "R132W"): {"ivosidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH1", "R132S"): {"ivosidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},

    # ── Additional IDH2 mutations ─────────────────────────────────────────────
    # INDIGO trial enrolled IDH2 R172K/W/G/S — vorasidenib L1 for low-grade glioma.
    ("IDH2", "R172W"): {"enasidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH2", "R172M"): {"enasidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH2", "R172G"): {"enasidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},
    ("IDH2", "R172S"): {"enasidenib": "LEVEL_1", "vorasidenib": "LEVEL_1"},

    # ── Hedgehog pathway — BCC and Medulloblastoma ────────────────────────────
    # Vismodegib (ERIVANCE, 2012) and sonidegib (BOLT, 2015) are both FDA-approved
    # for locally advanced/metastatic BCC. Sonidegib also approved for Hedgehog-
    # pathway-activated medulloblastoma (accelerated approval 2015).
    ("SMO", "MUTATION"): {"vismodegib": "LEVEL_1", "sonidegib": "LEVEL_1"},
    ("SMO", "W535L"):    {"vismodegib": "LEVEL_1", "sonidegib": "LEVEL_1"},
    ("SMO", "L412F"):    {"vismodegib": "LEVEL_1", "sonidegib": "LEVEL_1"},
    ("PTCH1", "LOSS"):        {"vismodegib": "LEVEL_2", "sonidegib": "LEVEL_2"},
    ("PTCH1", "TRUNCATING"):  {"vismodegib": "LEVEL_2", "sonidegib": "LEVEL_2"},

    # ── VHL — clear-cell RCC ──────────────────────────────────────────────────
    # Belzutifan (Welireg) FDA-approved 2021 for VHL disease-associated tumours
    # and 2023 for advanced ccRCC after prior VEGF/mTOR therapy (LITESPARK-005).
    ("VHL", "MUTATION"): {"belzutifan": "LEVEL_1"},
    ("VHL", "LOSS"): {
        "belzutifan": "LEVEL_1",
        "sunitinib": "LEVEL_2",
        "pazopanib": "LEVEL_2",
        "cabozantinib": "LEVEL_2",
        "axitinib": "LEVEL_2",
        "nivolumab": "LEVEL_2",
    },
    ("VHL", "TRUNCATION"): {
        "belzutifan": "LEVEL_1",
        "sunitinib": "LEVEL_2",
        "pazopanib": "LEVEL_2",
        "cabozantinib": "LEVEL_2",
        "axitinib": "LEVEL_2",
        "nivolumab": "LEVEL_2",
    },
    ("VHL", "TRUNCATING"): {"belzutifan": "LEVEL_1"},

    # ── Uveal melanoma — GNAQ/GNA11 Q209 hotspot ─────────────────────────────
    # Tebentafusp (Kimmtrak) is the first approved TCR bispecific; trial enrolled
    # HLA-A*02:01-positive metastatic uveal melanoma patients (IMCgp100-202).
    ("GNAQ", "Q209P"): {"tebentafusp": "LEVEL_1"},
    ("GNA11", "Q209L"): {"tebentafusp": "LEVEL_1"},
    ("GNA11", "Q209P"): {"tebentafusp": "LEVEL_1"},

    # ── EZH2 additional gain-of-function hotspots ─────────────────────────────
    # Tazemetostat (Tazverik) FDA-approved 2020 for relapsed/refractory FL with
    # EZH2-activating mutations (SYMPHONY trial). All Y646 residue substitutions
    # and the A682/A692 variants are established activating mutations.
    ("EZH2", "Y646F"): {"tazemetostat": "LEVEL_2"},
    ("EZH2", "Y646S"): {"tazemetostat": "LEVEL_2"},
    ("EZH2", "Y646C"): {"tazemetostat": "LEVEL_2"},
    ("EZH2", "Y646H"): {"tazemetostat": "LEVEL_2"},
    ("EZH2", "A682G"): {"tazemetostat": "LEVEL_2"},
    ("EZH2", "A692V"): {"tazemetostat": "LEVEL_2"},

    # ── HRAS — HNSCC and thyroid ──────────────────────────────────────────────
    # Tipifarnib (farnesyl-transferase inhibitor) is NOT FDA-approved.
    # All HRAS entries removed from evidence table (investigational only).
    ("HRAS", "Q61R"): {},
    ("HRAS", "Q61K"): {},
    ("HRAS", "G12V"): {},
    ("HRAS", "G13R"): {},

    # ── Additional PIK3CA activating hotspots ─────────────────────────────────
    ("PIK3CA", "H1047L"): {"alpelisib": "LEVEL_1", "inavolisib": "LEVEL_1"},
    ("PIK3CA", "E545A"):  {"alpelisib": "LEVEL_1"},
    ("PIK3CA", "E545K"):  {"alpelisib": "LEVEL_1", "inavolisib": "LEVEL_1", "capivasertib": "LEVEL_1", "copanlisib": "LEVEL_3A"},  # CAPItello-291

    # ── ESR1 additional resistance/ligand-binding mutations ───────────────────
    # Elacestrant LEVEL_1 for all ESR1 LBD mutations (EMERALD used any LBD mut).
    ("ESR1", "Y537N"):  {"elacestrant": "LEVEL_1", "fulvestrant": "LEVEL_2"},
    ("ESR1", "E380Q"):  {"elacestrant": "LEVEL_3A"},

    # ── RET activating point mutations — MTC ─────────────────────────────────
    # C634 cysteine mutations are MEN2A/FMTC germline hotspots.
    # Selpercatinib, vandetanib, and cabozantinib all cover these.
    ("RET", "C634F"): {"selpercatinib": "LEVEL_1", "vandetanib": "LEVEL_1", "cabozantinib": "LEVEL_1"},
    ("RET", "C634R"): {"selpercatinib": "LEVEL_1", "vandetanib": "LEVEL_1", "cabozantinib": "LEVEL_1"},
    ("RET", "C634Y"): {"selpercatinib": "LEVEL_1", "vandetanib": "LEVEL_1"},
    ("RET", "C634W"): {"selpercatinib": "LEVEL_1", "vandetanib": "LEVEL_1"},

    # ── MAP2K1 (MEK1) — MEK inhibitor sensitivity ─────────────────────────────
    # MAP2K1 gain-of-function mutations activate RAS–MAPK; MEK inhibitors active
    # in basket studies. Level 3A reflects investigational use (no FDA approval).
    ("MAP2K1", "E203K"):   {"cobimetinib": "LEVEL_3A", "trametinib": "LEVEL_3A", "binimetinib": "LEVEL_3A"},
    ("MAP2K1", "Q56P"):    {"cobimetinib": "LEVEL_3A", "trametinib": "LEVEL_3A"},
    ("MAP2K1", "MUTATION"):{"cobimetinib": "LEVEL_3A", "trametinib": "LEVEL_3A"},

    # ── NF1 — MAPK-pathway loss ───────────────────────────────────────────────
    # NF1-loss tumours have RAS hyperactivation; MEK inhibitors investigational.
    # Selumetinib has FDA approval for paediatric NF1-associated plexiform neurofibromas
    # (SPRINT Stratum 1 trial).
    ("NF1", "TRUNCATING"): {"selumetinib": "LEVEL_2", "trametinib": "LEVEL_3A", "cobimetinib": "LEVEL_3A"},
    ("NF1", "LOSS"):       {"selumetinib": "LEVEL_2", "trametinib": "LEVEL_3A"},
    ("NF1", "DELETION"):   {"selumetinib": "LEVEL_2", "trametinib": "LEVEL_3A"},

    # ── TSC1 / TSC2 / MTOR — mTOR pathway ────────────────────────────────────
    # Everolimus FDA-approved for TSC-associated tumours (EXIST-1/2, EXIST-3) and
    # for advanced RCC / neuroendocrine tumours / breast (post AI). Temsirolimus L2.
    ("TSC1",  "MUTATION"):   {"everolimus": "LEVEL_2", "temsirolimus": "LEVEL_3A"},
    ("TSC2",  "MUTATION"):   {"everolimus": "LEVEL_2", "temsirolimus": "LEVEL_3A"},
    ("MTOR",  "MUTATION"):   {"everolimus": "LEVEL_2", "temsirolimus": "LEVEL_2"},
    ("MTOR",  "E2014K"):     {"everolimus": "LEVEL_2"},
    ("MTOR",  "E1799K"):     {"everolimus": "LEVEL_2"},

    # ── Additional KIT GIST exon mutations ───────────────────────────────────
    # Exon 13/14 (KD1 domain) and exon 17/18 (KD2/activation loop) are secondary
    # resistance hotspots; avapritinib and ripretinib retain activity.
    ("KIT", "EXON13MUT"): {"regorafenib": "LEVEL_1", "ripretinib": "LEVEL_1", "sunitinib": "LEVEL_2"},
    ("KIT", "EXON14MUT"): {"regorafenib": "LEVEL_1", "ripretinib": "LEVEL_1"},
    ("KIT", "EXON17MUT"): {"avapritinib": "LEVEL_1", "ripretinib": "LEVEL_1"},
    ("KIT", "EXON18MUT"): {"avapritinib": "LEVEL_1", "ripretinib": "LEVEL_1"},

    # ── Additional FGFR3 hotspot mutations — bladder ──────────────────────────
    # S249C most common FGFR3 point mutation; Y373C and R248C are second/third
    # most frequent. All covered by erdafitinib THOR/BLC2001 trial inclusion criteria.
    ("FGFR3", "Y373C"): {"erdafitinib": "LEVEL_1"},
    ("FGFR3", "R248C"): {"erdafitinib": "LEVEL_1"},
    ("FGFR3", "G370C"): {"erdafitinib": "LEVEL_1"},
    ("FGFR3", "K650E"): {"erdafitinib": "LEVEL_1"},

    # ── PTEN loss — exploratory mTOR pathway ─────────────────────────────────
    # No direct PTEN-targeted drug approved. Downstream mTOR inhibitors show
    # activity in PTEN-null tumours (Level 3A basket evidence).
    ("PTEN", "LOSS"):      {"everolimus": "LEVEL_3A", "temsirolimus": "LEVEL_3A"},
    ("PTEN", "DELETION"):  {"everolimus": "LEVEL_3A"},

    # ── CDK4/CCND1 — cell-cycle pathway ──────────────────────────────────────
    # CDK4/6 inhibitors active in HR+/HER2- breast (and investigational in others).
    # CDK4 amplification: abemaciclib has specific CDKN2A-null/CDK4-amp signal.
    ("CDK4",  "AMPLIFICATION"): {"abemaciclib": "LEVEL_3A", "palbociclib": "LEVEL_3B"},
    ("CCND1", "AMPLIFICATION"): {"palbociclib": "LEVEL_3A", "ribociclib": "LEVEL_3A", "abemaciclib": "LEVEL_3A"},

    # ── BRCA1/2 additional rare pathogenic variants ───────────────────────────
    # Any BRCA1/2 pathogenic variant is clinically equivalent for PARP inhibitor
    # prescribing. The PATHOGENIC key covers all frameshift/truncating/splice
    # variants; additional alias keys route here as well.
    ("BRCA1", "TRUNCATING"): {"olaparib": "LEVEL_1", "niraparib": "LEVEL_1", "rucaparib": "LEVEL_1", "talazoparib": "LEVEL_1"},
    ("BRCA2", "TRUNCATING"): {"olaparib": "LEVEL_1", "niraparib": "LEVEL_1", "rucaparib": "LEVEL_1", "talazoparib": "LEVEL_1"},

    # ── PALB2 — BRCA pathway partner ─────────────────────────────────────────
    # PALB2 pathogenic variants confer PARP-inhibitor sensitivity in breast cancer
    # (OlympiAD-like signal; BRCA2-interaction partner). LEVEL_2 per OncoKB.
    ("PALB2", "PATHOGENIC"): {"olaparib": "LEVEL_2", "niraparib": "LEVEL_3A"},

    # ── CDK12 — HRD-like signature in prostate ───────────────────────────────
    # CDK12 biallelic loss in prostate cancer generates focal tandem duplications
    # and an immunogenic phenotype; olaparib shows some activity (Level 3A).
    ("CDK12", "BIALLELICLOSS"): {"olaparib": "LEVEL_3A", "nivolumab": "LEVEL_3A"},

    # ── ARID1A — SWI/SNF complex; EZH2 synthetic lethality ───────────────────
    # No approved direct targeted therapy. Tazemetostat shows synthetic lethality
    # signal in ARID1A-deficient tumours (EZH2 dependency).
    ("ARID1A", "TRUNCATING"): {"tazemetostat": "LEVEL_3B"},

    # ── POLE/POLD1 — ultra-mutator phenotype ─────────────────────────────────
    # POLE exonuclease domain mutations generate ultra-high TMB; pembrolizumab
    # is indicated via tumour-agnostic TMB-high approval (FDA 2020).
    ("POLE", "EXONUCLEASEDOMAINMUT"): {"pembrolizumab": "LEVEL_2", "dostarlimab": "LEVEL_3A"},
    ("POLD1", "EXONUCLEASEDOMAINMUT"): {"pembrolizumab": "LEVEL_2"},

    # ── RIT1 — rare fusion partner in NSCLC ──────────────────────────────────
    # RIT1 mutations activating MAPK; investigational MEK-inhibitor signal only.
    # Mostly negative control for the benchmark.

    # ── Additional MLH1 MSI-H alias ──────────────────────────────────────────
    # EpCAM promoter hypermethylation silences MLH1; MSI-H clinical behaviour.
    ("EPCAM", "TRUNCATING"): {"pembrolizumab": "LEVEL_2", "dostarlimab": "LEVEL_2"},

    # ── Additional RET fusion variants ───────────────────────────────────────
    ("RET", "CCDC6-RET"):   {"selpercatinib": "LEVEL_1", "pralsetinib": "LEVEL_1", "vandetanib": "LEVEL_2", "cabozantinib": "LEVEL_2"},
    ("RET", "NCOA4-RET"):   {"selpercatinib": "LEVEL_1", "pralsetinib": "LEVEL_1"},
    ("RET", "PRKAR1A-RET"): {"selpercatinib": "LEVEL_1", "pralsetinib": "LEVEL_1"},

    # ── ROS1 additional fusion variants ──────────────────────────────────────
    ("ROS1", "SLC34A2-ROS1"): {"crizotinib": "LEVEL_1", "entrectinib": "LEVEL_1", "lorlatinib": "LEVEL_1", "repotrectinib": "LEVEL_1", "taletrectinib": "LEVEL_1"},
    ("ROS1", "EZR-ROS1"):     {"crizotinib": "LEVEL_1", "entrectinib": "LEVEL_1", "lorlatinib": "LEVEL_1"},
    ("ROS1", "GOPC-ROS1"):    {"crizotinib": "LEVEL_1", "entrectinib": "LEVEL_1", "lorlatinib": "LEVEL_1"},

    # ── NTRK1 additional fusion variants ─────────────────────────────────────
    ("NTRK1", "ETV6-NTRK3"): {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1"},
    ("NTRK3", "ETV6-NTRK3"): {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1"},

    # ── ALK fusion variants ───────────────────────────────────────────────────
    ("ALK", "NPM1-ALK"):  {"crizotinib": "LEVEL_1", "brigatinib": "LEVEL_1", "ceritinib": "LEVEL_1", "alectinib": "LEVEL_2"},
    ("ALK", "TPM3-ALK"):  {"crizotinib": "LEVEL_1", "brigatinib": "LEVEL_1", "lorlatinib": "LEVEL_1"},
    ("ALK", "CLTC-ALK"):  {"crizotinib": "LEVEL_1", "brigatinib": "LEVEL_1"},

    # ── MPL mutations — Essential thrombocythemia/Myelofibrosis ──────────────
    # MPL W515L/K activates JAK-STAT; ruxolitinib applies like JAK2 V617F MPN.
    ("MPL", "W515L"): {"ruxolitinib": "LEVEL_1", "fedratinib": "LEVEL_2", "pacritinib": "LEVEL_2"},
    ("MPL", "W515K"): {"ruxolitinib": "LEVEL_1", "fedratinib": "LEVEL_2", "pacritinib": "LEVEL_2"},

    # ── BCL2 — venetoclax in CLL/AML ─────────────────────────────────────────
    ("BCL2", "AMPLIFICATION"): {"venetoclax": "LEVEL_1"},

    # ── DNMT3A — no targeted drug (negative control gene) ────────────────────
    # Included solely to generate negative-control benchmark cases.
    # Venetoclax+aza is used in AML regardless of DNMT3A status (DNMT3A is
    # prognostic, not a direct target); it is NOT a DNMT3A-targeted agent.
    # No entry here — system should return no_drug_verdict for DNMT3A mutations.

    # ══════════════════════════════════════════════════════════════════════════
    # EXPANSION BATCH — Evidence table entries 167–250+
    # Sources: OncoKB actionable genes, FDA approvals, ESMO guidelines,
    #          NCCN biomarker guidelines, published Phase 2/3 trial data
    # ══════════════════════════════════════════════════════════════════════════

    # ── STK11/LKB1 — synthetic lethality with KRAS; no direct drug ────────────
    # STK11 loss predicts poor response to IO; SMARCA4 co-loss relevant.
    # STE20 kinase family; no FDA-approved targeted drug yet.
    # Included as a negative-control gene for benchmarking.

    # ── SMARCA4 — EZH2 synthetic lethality ───────────────────────────────────
    # SMARCA4 loss creates dependency on EZH2; tazemetostat active preclinically.
    # FDA-approved for EZH2 gain-of-function in FL, not directly for SMARCA4 loss.
    ("SMARCA4", "LOSSOFFUNCTION"): {"tazemetostat": "LEVEL_3B"},
    ("SMARCA4", "Q555P"):            {"tazemetostat": "LEVEL_3B"},
    ("SMARCA4", "R1192W"):           {"tazemetostat": "LEVEL_3B"},

    # ── ARID1A — synthetic lethality ─────────────────────────────────────────
    # ARID1A loss creates dependency on HDAC2 and ARID1B; olaparib combinations.
    ("ARID1A", "LOSSOFFUNCTION"): {"olaparib": "LEVEL_3B", "tazemetostat": "LEVEL_3B"},
    ("ARID1A", "Q456*"):            {"olaparib": "LEVEL_3B"},

    # ── CDKN2A — CDK4/6 inhibitor indication ────────────────────────────────
    # p16 loss deregulates CDK4/6; CDK4/6i can restore cycle control.
    ("CDKN2A", "LOSS"):             {"palbociclib": "LEVEL_3B", "ribociclib": "LEVEL_3B", "abemaciclib": "LEVEL_3B"},
    ("CDKN2A", "P114L"):            {"palbociclib": "LEVEL_3B"},
    ("CDKN2A", "HOMOZYGOUSDELETION"): {"palbociclib": "LEVEL_3B", "abemaciclib": "LEVEL_3B"},

    # ── CDK4 amplification — CDK4/6 inhibitor ────────────────────────────────

    # ── RB1 — predictive of CDK4/6 inhibitor resistance ─────────────────────
    # RB1 loss is required for CDK4/6 pathway activity; predicts resistance.
    ("RB1", "LOSSOFFUNCTION"):     {"palbociclib": "LEVEL_R1", "ribociclib": "LEVEL_R1", "abemaciclib": "LEVEL_R1"},

    # ── CCNE1 amplification — CDK2 inhibitors; gemcitabine sensitivity ────────
    ("CCNE1", "AMPLIFICATION"):     {},  # alisertib investigational, not FDA-approved

    # ── MAP2K2 (MEK2) — MEK inhibitor ────────────────────────────────────────
    ("MAP2K2", "Q60P"):             {"trametinib": "LEVEL_2", "cobimetinib": "LEVEL_2"},
    ("MAP2K2", "P298L"):            {"trametinib": "LEVEL_2"},

    # ── RAF1 — RAS/MAPK pathway fusion/amplification ─────────────────────────
    ("RAF1", "AMPLIFICATION"):      {"sorafenib": "LEVEL_3B"},
    ("RAF1", "S257L"):              {"trametinib": "LEVEL_3B"},

    # ── NF2 — merlin loss; mTOR/FAK pathway ──────────────────────────────────
    ("NF2", "LOSSOFFUNCTION"):     {"everolimus": "LEVEL_3B"},  # defactinib investigational; everolimus has FDA use in NF2-related tumors

    # ── PTPN11 (SHP2) — allosteric SHP2 inhibitors ───────────────────────────
    ("PTPN11", "E76K"):             {},  # tnb-2814 and rmcc-4630 are not real FDA-approved drugs
    ("PTPN11", "G60R"):             {},  # tnb-2814 not an approved drug

    # ── KRAS G12D — no FDA-approved targeted agent (mrtx1133 investigational) ──
    ("KRAS", "G12D"):               {},
    # KRAS G12V — no FDA-approved targeted agent; adagrasib only approved for G12C
    ("KRAS", "G12V"):               {},
    # KRAS G13D — cetuximab resistance in CRC context
    ("KRAS", "G13D"):               {"cetuximab": "LEVEL_R1", "panitumumab": "LEVEL_R1"},

    # ── NRAS Q61K — MEK inhibitor (same as Q61R/Q61L) ────────────────────────

    # ── HRAS G13R — same class as Q61R (tipifarnib investigational, not FDA-approved) ─
    ("HRAS", "G13R"):               {},
    ("HRAS", "G13V"):               {},

    # ── FGFR1 amplification/mutation — infigratinib/pemigatinib ─────────────
    ("FGFR1", "AMPLIFICATION"):     {"infigratinib": "LEVEL_3B", "erdafitinib": "LEVEL_2"},
    ("FGFR1", "K656E"):             {"erdafitinib": "LEVEL_2"},
    ("FGFR1", "N546K"):             {"erdafitinib": "LEVEL_2"},

    # ── FGFR4 — fisogatinib investigational, no FDA approval ───────────────────
    ("FGFR4", "AMPLIFICATION"):     {},
    ("FGFR4", "V550L"):             {},
    ("FGFR4", "N535K"):             {},

    # ── ERBB3 (HER3) — patritumab deruxtecan ────────────────────────────────
    ("ERBB3", "AMPLIFICATION"):     {"patritumab-deruxtecan": "LEVEL_3B"},
    ("ERBB3", "V104L"):             {"patritumab-deruxtecan": "LEVEL_3B"},

    # ── ERBB4 (HER4) — neratinib activity in HER4-altered tumours ────────────
    ("ERBB4", "AMPLIFICATION"):     {"neratinib": "LEVEL_3B"},
    ("ERBB4", "E452K"):             {"neratinib": "LEVEL_3B"},

    # ── BRCA1 additional splice variants ─────────────────────────────────────
    ("BRCA1", "5382INSC"):          {"olaparib": "LEVEL_1", "rucaparib": "LEVEL_2", "niraparib": "LEVEL_2"},
    ("BRCA1", "185DELAG"):          {"olaparib": "LEVEL_1"},
    ("BRCA1", "SPLICESITE"):        {"olaparib": "LEVEL_1", "niraparib": "LEVEL_2"},

    # ── BRCA2 additional variants ────────────────────────────────────────────
    ("BRCA2", "6174DELT"):          {"olaparib": "LEVEL_1", "rucaparib": "LEVEL_2"},
    ("BRCA2", "IVS7+1G>A"):        {"olaparib": "LEVEL_1"},

    # ── RAD51C/RAD51D — homologous recombination deficiency ──────────────────
    ("RAD51C", "PATHOGENIC"):       {"olaparib": "LEVEL_2", "rucaparib": "LEVEL_2"},
    ("RAD51D", "PATHOGENIC"):       {"olaparib": "LEVEL_2", "niraparib": "LEVEL_2"},

    # ── CHEK2 — germline, moderate HR deficiency ──────────────────────────────
    ("CHEK2", "I157T"):             {"olaparib": "LEVEL_3B"},
    ("CHEK2", "1100DELC"):         {"olaparib": "LEVEL_3B"},

    # ── PTEN additional variants ─────────────────────────────────────────────
    # PTEN loss activates PI3K/AKT; PI3K inhibitors apply.
    ("PTEN", "HOMOZYGOUSDELETION"): {"alpelisib": "LEVEL_2", "capivasertib": "LEVEL_2"},
    ("PTEN", "R130Q"):              {"alpelisib": "LEVEL_2"},
    ("PTEN", "R233*"):              {"alpelisib": "LEVEL_2"},

    # ── AKT1 mutations — capivasertib (FDA-approved 2023) ────────────────────
    # AKT1 E17K now in primary section with full ipatasertib/alpelisib entries.
    ("AKT1", "AMPLIFICATION"):      {"capivasertib": "LEVEL_2"},

    # ── AKT2 amplification ────────────────────────────────────────────────────
    ("AKT2", "AMPLIFICATION"):      {"capivasertib": "LEVEL_2"},

    # ── PIK3CA H1047L and supplemental hotspots ───────────────────────────────
    # H1047R now in primary table; H1047L here; Q546K moved to primary.
    ("PIK3CA", "H1047L"):           {"alpelisib": "LEVEL_1", "inavolisib": "LEVEL_1", "capivasertib": "LEVEL_1"},
    ("PIK3CA", "E545G"):            {"alpelisib": "LEVEL_1", "inavolisib": "LEVEL_1"},
    # Q546K and Q546E moved to primary section with full drug set.
    ("PIK3CA", "G1049R"):           {"alpelisib": "LEVEL_2", "inavolisib": "LEVEL_2"},

    # ── mTOR additional hotspots ─────────────────────────────────────────────
    ("MTOR", "S2215F"):             {"everolimus": "LEVEL_3B", "temsirolimus": "LEVEL_3B"},
    ("MTOR", "L1460P"):             {"everolimus": "LEVEL_3B"},

    # ── JAK1 — ruxolitinib in MPNs with JAK1 mutations ───────────────────────
    ("JAK1", "V658F"):              {"ruxolitinib": "LEVEL_2", "fedratinib": "LEVEL_2"},
    ("JAK1", "A634D"):              {"ruxolitinib": "LEVEL_3B"},

    # ── STAT3 — navitoclax + JAK inhibitor combos ────────────────────────────
    ("STAT3", "GAINOFFUNCTION"):   {"ruxolitinib": "LEVEL_3B"},
    ("STAT3", "Y640F"):             {"ruxolitinib": "LEVEL_3B"},

    # ── ABL1 additional resistance mutations ─────────────────────────────────
    # Asciminib specifically targets T315I (myristoyl pocket inhibitor)
    ("ABL1", "V299L"):              {"dasatinib": "LEVEL_R1", "bosutinib": "LEVEL_R1", "nilotinib": "LEVEL_2", "asciminib": "LEVEL_2"},
    ("ABL1", "F317L"):              {"dasatinib": "LEVEL_R1", "nilotinib": "LEVEL_2", "bosutinib": "LEVEL_2", "asciminib": "LEVEL_2"},
    ("ABL1", "Y253H"):              {"imatinib": "LEVEL_R1", "dasatinib": "LEVEL_1", "asciminib": "LEVEL_2"},

    # ── FLT3 additional variants ─────────────────────────────────────────────
    # D835Y: FLT3 activation loop; quizartinib less active, gilteritinib active
    ("FLT3", "D835Y"):              {"gilteritinib": "LEVEL_1", "quizartinib": "LEVEL_R1", "midostaurin": "LEVEL_2"},
    ("FLT3", "D835H"):              {"gilteritinib": "LEVEL_1", "midostaurin": "LEVEL_2"},
    # FLT3 Y842 — activation loop, gilteritinib-sensitive
    ("FLT3", "Y842C"):              {"gilteritinib": "LEVEL_2"},

    # ── IDH1/IDH2 additional hotspots ────────────────────────────────────────
    # R132H, R132C, R132L, R132G, R132W, R132S now in primary section with vorasidenib.
    # R172K, R172W, R172G, R172M, R172S now in primary section with vorasidenib.
    # (Removed duplicates from this block to avoid last-write overwriting better entries.)

    # ── KIT additional GIST variants ─────────────────────────────────────────
    # Exon 17 (D816) — D816V already in primary table with midostaurin+sunitinib; add D820E
    ("KIT", "D820E"):               {"avapritinib": "LEVEL_1"},
    # Exon 13 (V654A) — sunitinib-resistant; regorafenib active
    ("KIT", "V654A"):               {"sunitinib": "LEVEL_R1", "regorafenib": "LEVEL_2"},
    ("KIT", "T670I"):               {"sunitinib": "LEVEL_R1", "regorafenib": "LEVEL_2"},

    # ── PDGFRA additional variants ───────────────────────────────────────────
    # Exon 14 (T674I) — imatinib resistant; sunitinib active
    ("PDGFRA", "T674I"):            {"imatinib": "LEVEL_R1", "sunitinib": "LEVEL_2"},
    # Exon 18 D842V (already in table as D842V) — add D842E, D842Y variants
    ("PDGFRA", "D842E"):            {"avapritinib": "LEVEL_1"},
    ("PDGFRA", "D842Y"):            {"avapritinib": "LEVEL_1"},

    # ── NTRK1 additional fusions ─────────────────────────────────────────────
    ("NTRK1", "TPM3-NTRK1"):       {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1", "repotrectinib": "LEVEL_1"},
    ("NTRK1", "TPR-NTRK1"):        {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1", "repotrectinib": "LEVEL_1"},
    ("NTRK1", "G595R"):             {"larotrectinib": "LEVEL_R1"},  # TRK resistance; selitrectinib not FDA-approved, removed

    # ── NTRK2 additional fusions ─────────────────────────────────────────────
    ("NTRK2", "STRN-NTRK2"):       {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1", "repotrectinib": "LEVEL_1"},

    # ── NTRK3 additional fusions ─────────────────────────────────────────────
    # NOTE: ETV6-NTRK3 in infantile fibrosarcoma (age < 2 yrs): repotrectinib NOT added here
    # (repotrectinib approved for NTRK fusion-positive solid tumors in patients ≥12 years only)
    ("NTRK3", "ETV6-NTRK3"):       {"larotrectinib": "LEVEL_1", "entrectinib": "LEVEL_1"},

    # ── RET additional fusions ───────────────────────────────────────────────

    # ── ROS1 additional fusions ──────────────────────────────────────────────
    # EZR-ROS1 already in primary table with lorlatinib=L1; remove duplicate that loses lorlatinib
    # G2032R already in primary table with repotrectinib+lorlatinib=L1; remove inferior duplicate
    ("ROS1", "TPM3-ROS1"):          {"crizotinib": "LEVEL_1"},

    # ── ALK resistance mutations (solvent-front, gatekeeper) ─────────────────
    # G1202R already in primary table with same data; remove duplicate
    ("ALK", "I1171N"):              {"brigatinib": "LEVEL_2", "lorlatinib": "LEVEL_2"},
    ("ALK", "L1196M"):              {"crizotinib": "LEVEL_R1", "alectinib": "LEVEL_1", "brigatinib": "LEVEL_1"},

    # ── MET amplification (high-level) ───────────────────────────────────────
    ("MET", "Y1230H"):              {"capmatinib": "LEVEL_R1", "crizotinib": "LEVEL_R1"},  # acquired resistance

    # ── ESR1 additional resistance mutations ─────────────────────────────────
    ("ESR1", "Y537C"):              {"elacestrant": "LEVEL_1"},

    # ── AR additional mutations ───────────────────────────────────────────────
    ("AR", "L702H"):                {"enzalutamide": "LEVEL_R1", "abiraterone": "LEVEL_R1"},
    ("AR", "W742C"):                {"enzalutamide": "LEVEL_R1"},
    ("AR", "H875Y"):                {"enzalutamide": "LEVEL_R1"},
    ("AR", "L868V"):                {"abiraterone": "LEVEL_R1"},

    # ── ERBB2 additional variants ────────────────────────────────────────────
    ("ERBB2", "Y772A775DUP"):       {"trastuzumab-deruxtecan": "LEVEL_2"},  # poziotinib removed (FDA-rejected 2022)
    ("ERBB2", "A775G776INSYVMA"):  {"trastuzumab-deruxtecan": "LEVEL_2"},
    ("ERBB2", "V777L"):             {"neratinib": "LEVEL_2", "afatinib": "LEVEL_2"},

    # ── EGFR additional variants ─────────────────────────────────────────────
    ("EGFR", "L747S"):              {"afatinib": "LEVEL_2"},
    ("EGFR", "A750P"):              {"osimertinib": "LEVEL_2"},
    ("EGFR", "C797S"):              {"osimertinib": "LEVEL_R1"},
    ("EGFR", "L792H"):              {"osimertinib": "LEVEL_R1"},
    # Specific named EGFR exon 20 insertion variants (canonical EXON20INS handled in primary table)
    # NOTE: mobocertinib (Exkivity) was withdrawn by Takeda Nov 2023 — removed from all entries
    ("EGFR", "A763Y764INSFQEA"):  {"amivantamab": "LEVEL_1"},
    ("EGFR", "V769D770INSASVDN"): {"amivantamab": "LEVEL_1"},

    # ── MAP2K1 additional variants ────────────────────────────────────────────
    ("MAP2K1", "F53L"):             {"trametinib": "LEVEL_2", "cobimetinib": "LEVEL_2"},
    ("MAP2K1", "P387S"):            {"trametinib": "LEVEL_3B"},

    # ── BRAF non-V600 variants ───────────────────────────────────────────────
    ("BRAF", "L597V"):              {"trametinib": "LEVEL_2"},
    ("BRAF", "L597R"):              {"trametinib": "LEVEL_2"},
    ("BRAF", "K601E"):              {"trametinib": "LEVEL_2"},
    ("BRAF", "G469A"):              {"trametinib": "LEVEL_2"},
    # BRAF Class 3 loss-of-function — MEK inhibitors, not BRAF inhibitors
    ("BRAF", "D594N"):              {"trametinib": "LEVEL_2", "vemurafenib": "LEVEL_R1"},
    ("BRAF", "G466V"):              {"trametinib": "LEVEL_2"},

    # ── CCND1 amplification — CDK4/6i in ER+ breast ──────────────────────────

    # ── ATM additional mutations ─────────────────────────────────────────────
    ("ATM", "MISSENSE"):            {"olaparib": "LEVEL_2"},

    # ── POLE/POLD1 ───────────────────────────────────────────────────────────
    # Already present; add specific hotspots
    ("POLD1", "D316H"):             {"pembrolizumab": "LEVEL_2", "nivolumab": "LEVEL_2"},
    ("POLE",  "V411L"):             {"pembrolizumab": "LEVEL_2"},
    ("POLE",  "L424V"):             {"pembrolizumab": "LEVEL_2"},

    # ── CD274 (PD-L1) amplification ──────────────────────────────────────────
    ("CD274", "AMPLIFICATION"):     {"pembrolizumab": "LEVEL_1", "nivolumab": "LEVEL_1", "atezolizumab": "LEVEL_1"},

    # ── SRC — dasatinib off-label in melanoma/TNBC ───────────────────────────
    ("SRC", "AMPLIFICATION"):       {"dasatinib": "LEVEL_3B"},

    # ── EPHA2 — regofenib/dasatinib (TKI activity) ───────────────────────────
    ("EPHA2", "AMPLIFICATION"):     {"dasatinib": "LEVEL_3B"},

    # ── MDM2/MDM4 amplification — MDM2 inhibitors ────────────────────────────
    ("MDM2", "AMPLIFICATION"):      {},  # milademetan/navtemadlin investigational, not FDA-approved
    ("MDM4", "AMPLIFICATION"):      {"milademetan": "LEVEL_3B"},

    # ── TP53 — MDM2i only when MDM2 not amplified; otherwise ─────────────────
    # Wild-type TP53 is required for MDM2 inhibitors to work.
    # No direct targetable entry — left as negative control for TP53 mutations.

    # ── DICER1 — no targeted drug ─────────────────────────────────────────────
    # Included only for negative control completeness.

    # ── SDHB/SDHC/SDHD — succinate dehydrogenase loss (GIST, paraganglioma) ──
    ("SDHB", "LOSSOFFUNCTION"):    {"sunitinib": "LEVEL_2"},
    ("SDHC", "LOSSOFFUNCTION"):    {"sunitinib": "LEVEL_2"},

    # ── VEGFA amplification — bevacizumab / ramucirumab ──────────────────────
    ("VEGFA", "AMPLIFICATION"):     {"bevacizumab": "LEVEL_2", "ramucirumab": "LEVEL_2"},

    # ── DNMT3A — no direct targeted agent ────────────────────────────────────
    # Azacitidine/venetoclax is standard AML care regardless of DNMT3A status;
    # not DNMT3A-specific. Consistent with negative control at line ~678.
    # ("DNMT3A", "R882H"): removed — not mutation-targeted
    # ("DNMT3A", "R882C"): removed — not mutation-targeted

    # ── TET2 — azacitidine in AML/MDS ────────────────────────────────────────
    ("TET2", "LOSSOFFUNCTION"):    {"azacitidine": "LEVEL_2", "venetoclax": "LEVEL_2"},

    # ── RUNX1 — enasidenib/azacitidine in AML ────────────────────────────────
    ("RUNX1", "RUNTDOMAINMUT"):    {"azacitidine": "LEVEL_2"},

    # ── EZH2 additional variants ─────────────────────────────────────────────
    ("EZH2", "F687L"):              {"tazemetostat": "LEVEL_3B"},
    ("EZH2", "A677G"):              {"tazemetostat": "LEVEL_3B"},
    ("EZH2", "Y646F"):              {"tazemetostat": "LEVEL_3B"},
    ("EZH2", "Y646H"):              {"tazemetostat": "LEVEL_3B"},

    # ── CALR additional variant ───────────────────────────────────────────────
    ("CALR", "TYPE2"):              {"ruxolitinib": "LEVEL_1", "fedratinib": "LEVEL_2"},

    # ── ASXL1 — azacitidine in MPN/MDS ──────────────────────────────────────
    ("ASXL1", "G646WFS"):           {"ruxolitinib": "LEVEL_2", "azacitidine": "LEVEL_2"},
    ("ASXL1", "LOSSOFFUNCTION"):   {"azacitidine": "LEVEL_2"},

    # ── NPM1 additional variant ───────────────────────────────────────────────
    # W288Cfs is type A insertion; ivosidenib/enasidenib for co-IDH cases.
    ("NPM1", "W288CFS"):            {"midostaurin": "LEVEL_1", "venetoclax": "LEVEL_1"},

    # ── IKZF1 — lenalidomide in B-ALL ────────────────────────────────────────
    ("IKZF1", "LOSSOFFUNCTION"):   {"lenalidomide": "LEVEL_2"},

    # ── BTK — ibrutinib in CLL; venetoclax for resistance ────────────────────
    ("BTK", "AMPLIFICATION"):       {"ibrutinib": "LEVEL_1", "acalabrutinib": "LEVEL_1"},
    ("BTK", "C481S"):               {"ibrutinib": "LEVEL_R1", "pirtobrutinib": "LEVEL_1", "venetoclax": "LEVEL_1"},

    # ── WT1 — azacitidine in AML ─────────────────────────────────────────────
    ("WT1", "LOSSOFFUNCTION"):     {"azacitidine": "LEVEL_3B"},

    # ── RNF43 — porcupine inhibitors in RSPO-translocation CRC ───────────────
    ("RNF43", "G659Vfs"):           {},  # wnt-974 investigational, not FDA-approved

    # ── FBXW7 — negative regulator; mTOR/CDK4/6 sensitivity ─────────────────
    ("FBXW7", "LOSSOFFUNCTION"):   {"everolimus": "LEVEL_3B"},

    # ── BRIP1 — homologous recombination ─────────────────────────────────────
    ("BRIP1", "PATHOGENIC"):        {"olaparib": "LEVEL_3B", "niraparib": "LEVEL_3B"},

    # ── NBN (NBS1) — HR deficiency ───────────────────────────────────────────
    ("NBN", "PATHOGENIC"):          {"olaparib": "LEVEL_3B"},

    # ── KDR (VEGFR2) — sunitinib/sorafenib ───────────────────────────────────
    ("KDR", "AMPLIFICATION"):       {"sunitinib": "LEVEL_2", "sorafenib": "LEVEL_2"},
    ("KDR", "V297I"):               {"sunitinib": "LEVEL_3B"},

    # ── CTNNB1 (beta-catenin) — WNT pathway (wnt-974 investigational, no FDA-approved targeted agent) ──
    ("CTNNB1", "GAINOFFUNCTION"):  {},
    ("CTNNB1", "S45F"):             {},

    # ── GAS6 / AXL axis ──────────────────────────────────────────────────────
    ("AXL", "AMPLIFICATION"):       {},  # bemcentinib investigational, not FDA-approved

    # ── CDH1 (E-cadherin) — HDAC inhibitors in lobular breast ────────────────
    ("CDH1", "LOSSOFFUNCTION"):    {},  # entinostat investigational for CDH1 LOF, not FDA-approved

    # ══════════════════════════════════════════════════════════════════════════
    # NEW CLINICAL ENTRIES — Added from CIViC Level A/B evidence + recent FDA approvals
    # Sources: CIViC nightly bulk (civicdb.org, CC BY-SA 4.0), FDA approvals 2023-2025,
    #          OncoKB public database, ESMO/NCCN guidelines
    # ══════════════════════════════════════════════════════════════════════════

    # ── H3-3A K28M (H3.3 K27M) — Diffuse Midline Glioma ─────────────────────
    # Dordaviprone (ONC201) FDA-approved May 2024 (PNOC008 trial).
    # DRD2-antagonist mechanism; only agent with glioma-specific approval.
    ("H3-3A", "K28M"):              {"dordaviprone": "LEVEL_1"},
    ("H3-3A", "K27M"):              {"dordaviprone": "LEVEL_1"},
    ("H3C2",  "K28M"):              {"dordaviprone": "LEVEL_1"},  # alternative gene symbol

    # ── MGMT promoter methylation — Glioblastoma ─────────────────────────────
    # MGMT methylation predicts benefit from temozolomide (EORTC 26981).
    # Standard of care in GBM (Stupp protocol): RT + TMZ.
    ("MGMT", "METHYLATION"):        {"temozolomide": "LEVEL_1", "bevacizumab": "LEVEL_3A"},
    ("MGMT", "PROMOTERMETHYLATION"):{"temozolomide": "LEVEL_1"},

    # ── PML::RARA fusion — Acute Promyelocytic Leukemia (APL) ────────────────
    # Tretinoin (ATRA) + arsenic trioxide is curative-intent standard of care in APL
    # (APL0406 / GIMEMA trial). Both FDA-approved.
    ("PML",  "PML-RARA"):           {"tretinoin": "LEVEL_1", "arsenic trioxide": "LEVEL_1"},
    ("RARA", "PML-RARA"):           {"tretinoin": "LEVEL_1", "arsenic trioxide": "LEVEL_1"},
    ("PML",  "FUSION"):             {"tretinoin": "LEVEL_1", "arsenic trioxide": "LEVEL_1"},

    # ── POLE exonuclease domain mutations — Ultra-mutator / TMB-extreme ──────
    # POLE P286R, V411L, S459F, etc. create extremely high TMB → exceptional IO response.
    # Pembrolizumab pan-tumor L1 for TMB-H (KEYNOTE-158). Dostarlimab also active.
    ("POLE", "MUTATION"):           {"pembrolizumab": "LEVEL_1", "dostarlimab": "LEVEL_1"},
    ("POLE", "P286R"):              {"pembrolizumab": "LEVEL_1", "nivolumab": "LEVEL_1", "dostarlimab": "LEVEL_1"},  # GARNET/DUO-E FDA 2022
    ("POLE", "S459F"):              {"pembrolizumab": "LEVEL_1"},
    ("POLD1","MUTATION"):           {"pembrolizumab": "LEVEL_1", "dostarlimab": "LEVEL_1"},

    # ── FGFR1 fusion — Myeloid/lymphoid neoplasms with eosinophilia ──────────
    # Pemigatinib FDA-approved 2022 for relapsed/refractory myeloid/lymphoid neoplasms
    # with FGFR1 rearrangement (FIGHT-203).
    ("FGFR1", "FUSION"):            {"pemigatinib": "LEVEL_1"},
    ("FGFR1", "REARRANGEMENT"):     {"pemigatinib": "LEVEL_1"},

    # ── BRAF V600 (generic/catch-all for all V600 variants) ──────────────────
    # For patients where sequencing reports BRAF V600 without specifying E/K/R.
    # Encorafenib+binimetinib melanoma FDA-approved 2018 (COLUMBUS, MEKTOVI+BRAFTOVI).
    # Dabrafenib+trametinib FDA-approved for melanoma, NSCLC, thyroid (ATC), LGG.
    ("BRAF", "V600"):               {
        "vemurafenib": "LEVEL_1",
        "dabrafenib": "LEVEL_1",
        "trametinib": "LEVEL_1",
        "encorafenib": "LEVEL_1",
        "binimetinib": "LEVEL_1",
    },

    # ── DNMT3A R882 — NOTE: negative control in benchmark ────────────────────
    # DNMT3A R882H/C are NOT direct drug targets. Azacitidine/venetoclax are
    # standard AML care regardless of DNMT3A status. The benchmark treats this
    # as a negative control (no mutation-targeted drug). Leave empty.
    # ("DNMT3A", "R882H"): {}  # intentionally excluded — negative control
    # ("DNMT3A", "R882C"): {}  # intentionally excluded — negative control

    # ── KRAS G12C NSCLC additional agents ────────────────────────────────────
    # Divarasib (GDC-6036) Phase 1/2 results (KRYSTAL-like), CIViC Level B for NSCLC.
    # Not yet FDA-approved but high-confidence emerging agent.
    # Glecirasib (BBI-2493) also showing Phase 2 activity.
    # KRAS G12C is already in the primary table above with full drug set.
    # Duplicate removed to prevent last-write overwrite.

    # ── CLDN18 (Claudin-18.2) — Gastric/GEJ cancer ───────────────────────────
    # Zolbetuximab (VYLOY) FDA-approved Oct 2024 (SPOTLIGHT + GLOW trials).
    # First-line gastric/GEJ for CLDN18.2-positive (≥75% cells 2+/3+ IHC).
    # Combines with FOLFOX or CAPOX chemotherapy backbone.
    ("CLDN18", "OVEREXPRESSION"):   {"zolbetuximab": "LEVEL_1"},
    ("CLDN18", "AMPLIFICATION"):    {"zolbetuximab": "LEVEL_1"},
    # Fallback: generic CLDN18.2 positivity (IHC-reported, not sequencing-based)
    ("CLDN18", "EXPRESSION"):       {"zolbetuximab": "LEVEL_2"},

    # ── DLL3 (Delta-like ligand 3) — Small Cell Lung Cancer (SCLC) ───────────
    # Tarlatamab-dlle (Imdelltra) FDA-approved May 2024 (DeLLphi-301 trial).
    # Bispecific T-cell engager (BiTE) for relapsed/refractory SCLC after platinum.
    # DLL3 is highly expressed in SCLC vs normal tissue → tumour-selective.
    ("DLL3", "OVEREXPRESSION"):     {"tarlatamab": "LEVEL_1"},
    ("DLL3", "AMPLIFICATION"):      {"tarlatamab": "LEVEL_1"},
    ("DLL3", "EXPRESSION"):         {"tarlatamab": "LEVEL_2"},

    # ── TROP2 (TACSTD2) — TNBC / NSCLC / Urothelial / Cervical ─────────────
    # Sacituzumab govitecan (Trodelvy) FDA-approved 2020/2021/2023/2024:
    #   - TNBC (relapsed/refractory, ASCENT trial) — 2020
    #   - Urothelial (after platinum + PD-1/L1, TROPHY-U-01) — 2021
    #   - NSCLC (after platinum + IO, EVOKE-01) — 2024 (accelerated)
    #   - HR+/HER2- breast (SG-TROPiCS-02) — 2023
    # Datopotamab deruxtecan (Dato-DXd) FDA-approved 2024 for NSCLC + HR+/HER2- breast.
    ("TACSTD2", "OVEREXPRESSION"):  {
        "sacituzumab govitecan": "LEVEL_3B",
        "datopotamab deruxtecan": "LEVEL_3B",
    },
    ("TACSTD2", "AMPLIFICATION"):   {
        "sacituzumab govitecan": "LEVEL_3B",
        "datopotamab deruxtecan": "LEVEL_3B",
    },

    # ── NECTIN4 — Urothelial carcinoma ───────────────────────────────────────
    # Enfortumab vedotin (Padcev) FDA-approved 2019 (accelerated), 2023 (full).
    # EV-302 trial: EV + pembrolizumab superior to platinum-based chemo in 1L.
    # Combination EV + pembrolizumab FDA-approved Dec 2023 (1L unresectable/metastatic UC).
    ("NECTIN4", "OVEREXPRESSION"):  {
        "enfortumab vedotin": "LEVEL_1",
        "pembrolizumab": "LEVEL_1",
    },
    ("NECTIN4", "AMPLIFICATION"):   {"enfortumab vedotin": "LEVEL_1"},

    # ── HER3 (ERBB3) — NSCLC / Breast cancer ────────────────────────────────
    # Patritumab deruxtecan (HER3-DXd) FDA-accelerated approval Jan 2025
    # for HER3-expressing NSCLC after EGFR-targeted therapy + platinum (HERTHENA-Lung01).
    # Already present in primary table (line ~908); adding EXPRESSION key as fallback.
    ("ERBB3", "OVEREXPRESSION"):    {"patritumab deruxtecan": "LEVEL_3B"},
    ("ERBB3", "AMPLIFICATION"):     {"patritumab deruxtecan": "LEVEL_3B"},

    # ── FRα (FOLR1) — Ovarian cancer / Endometrial cancer ───────────────────
    # Mirvetuximab soravtansine (Elahere) FDA-approved Nov 2022 (SORAYA trial),
    # full approval Oct 2023 (MIRASOL trial) for FRα-high platinum-resistant ovarian cancer.
    # Luveltamab tazevibulin (IMGN151) FDA Breakthrough designation.
    ("FOLR1", "OVEREXPRESSION"):    {"mirvetuximab soravtansine": "LEVEL_1"},
    ("FOLR1", "AMPLIFICATION"):     {"mirvetuximab soravtansine": "LEVEL_1"},
    ("FOLR1", "HIGH"):              {"mirvetuximab soravtansine": "LEVEL_1"},
}


def _normalise_public_key_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _normalise_level_token(level: str) -> Optional[str]:
    lv = str(level or "").strip().upper().replace(" ", "")
    if not lv:
        return None
    aliases = {
        "1": "LEVEL_1",
        "2": "LEVEL_2",
        "3A": "LEVEL_3A",
        "3B": "LEVEL_3B",
        "4": "LEVEL_4",
        "R1": "LEVEL_R1",
        "R2": "LEVEL_R2",
    }
    if lv in aliases:
        return aliases[lv]
    if lv.startswith("LEVEL") and "_" not in lv:
        lv = lv.replace("LEVEL", "LEVEL_", 1)
    if lv.startswith("LEVEL_"):
        return lv
    return None


def _pick_field(row: dict[str, str], candidates: tuple[str, ...]) -> str:
    lookup = {_normalise_public_key_token(k): v for k, v in row.items()}
    for cand in candidates:
        value = lookup.get(_normalise_public_key_token(cand), "")
        if value:
            return str(value).strip()
    return ""


def _normalise_public_alteration(alt: str) -> str:
    # Strips the colon for the same reason _normalise_alteration does: HGVS and
    # ISCN write fusions as EML4::ALK. This is the sibling normaliser used when
    # loading the public OncoKB dump, and it carried the identical gap, so a
    # fusion arriving from the flat file keyed differently from the same fusion
    # arriving from a submission. Found by a mutation test on the other one.
    s = re.sub(r"^p\.", "", str(alt or ""), flags=re.IGNORECASE).strip().upper()
    s = re.sub(r"[.\-_ :]", "", s)
    return s


def _split_drug_names(raw_drugs: str) -> list[str]:
    if not raw_drugs:
        return []
    parts = re.split(r"\s*\+\s*|\s*;\s*|\s*,\s*|\s*/\s*", raw_drugs)
    cleaned: list[str] = []
    for p in parts:
        d = re.sub(r"\([^)]*\)", "", p).strip().lower()
        if d:
            cleaned.append(d)
    return cleaned


def _iter_dump_rows(text: str):
    r"""Yield dict rows from an OncoKB dump, tab- or whitespace-separated.

    The published dump is tab-separated, but the documented workaround for a
    401 is to download it from the dataAccess page by hand, and a file that has
    been through a browser or a copy-paste arrives column-aligned with runs of
    spaces and no tabs at all.

    That is not hypothetical. The cache file committed to this repository has
    zero tab characters and eight-space separators, so csv.DictReader with
    delimiter="\t" read the entire header as ONE column, every field lookup
    missed, every row was skipped, and 253 real rows of OncoKB data parsed to
    nothing. Nothing said so: an unparseable cache and an absent cache both
    produced an empty table.

    Splitting on two-or-more spaces rather than one is what keeps
    "BCR-ABL1 Fusion" and "Chronic Myelogenous Leukemia" intact.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return
    # Strip a byte-order mark; it survives a browser download and would
    # otherwise corrupt the first column name.
    lines[0] = lines[0].lstrip("﻿")

    if "\t" in lines[0]:
        yield from csv.DictReader(lines, delimiter="\t")
        return

    header = re.split(r" {2,}", lines[0].strip())
    if len(header) < 2:
        return
    logger.info(
        "[OncoKB] dump has no tabs; reading %d whitespace-aligned columns",
        len(header),
    )
    for line in lines[1:]:
        fields = re.split(r" {2,}", line.strip())
        if len(fields) < 2:
            continue
        fields += [""] * (len(header) - len(fields))
        yield dict(zip(header, fields))


# Levels the dump may contribute to the actionability table: approved or
# standard-of-care tiers, plus resistance, which is a safety floor rather than a
# recommendation. Investigational tiers (3A, 3B, 4) are excluded; see the note
# in _parse_oncokb_public_dump_tsv.
_DUMP_ADMISSIBLE_LEVELS = frozenset(
    {"LEVEL_1", "LEVEL_2", "LEVEL_2A", "LEVEL_2B", "LEVEL_R1", "LEVEL_R2"}
)

# Sensitising levels, strongest first. Resistance levels are deliberately not
# on this scale: they mean the opposite thing, not a weaker version of it.
_SENSITISING_STRENGTH = ("LEVEL_1", "LEVEL_2", "LEVEL_3A", "LEVEL_3B", "LEVEL_4")


def _reconcile_cross_cancer_levels(first: str, second: str) -> Optional[str]:
    """Resolve two levels for one gene, alteration and drug, or refuse to.

    The dump is one row per cancer type and this table has no cancer dimension,
    so the same drug arrives more than once with different levels. Those splits
    are not all the same kind of disagreement.

        BRAF V600E  Melanoma           LEVEL_1   Vemurafenib
        BRAF V600E  Colorectal Cancer  LEVEL_R1  Vemurafenib

    is a contradiction: sensitising in one cancer, resistant in another. No
    single value is right without the cancer context, so this returns None and
    the caller drops the entry.

        ERBB2 Amplification  Breast Cancer  LEVEL_1  Trastuzumab
        ERBB2 Amplification  <other>        LEVEL_2  Trastuzumab

    is not a contradiction. Both say the drug works; they differ on how strong
    the evidence is. Dropping those would discard real actionability to avoid a
    disagreement that has a safe answer, so the weaker level is kept. The drug
    still surfaces, and the report does not claim standard-of-care support in a
    cancer where only lower-tier evidence exists.

    Of the ten conflicts in the shipped dump, two are contradictions and eight
    are strength differences.
    """
    a = _normalise_level_token(first)
    b = _normalise_level_token(second)
    if a is None or b is None:
        return None
    a_resistant = a.startswith("LEVEL_R")
    b_resistant = b.startswith("LEVEL_R")

    if a_resistant != b_resistant:
        return None  # sensitising against resistant: genuinely unrepresentable

    if a_resistant:
        # Both resistance. Keep the stronger warning; R1 outranks R2.
        return "LEVEL_R1" if "LEVEL_R1" in (a, b) else a

    ranks = [
        _SENSITISING_STRENGTH.index(lv)
        for lv in (a, b)
        if lv in _SENSITISING_STRENGTH
    ]
    if len(ranks) != 2:
        return None
    return _SENSITISING_STRENGTH[max(ranks)]


def _parse_oncokb_public_dump_tsv(tsv_text: str) -> dict[tuple[str, str], dict[str, str]]:
    parsed: dict[tuple[str, str], dict[str, str]] = {}
    # Drugs whose level differs between cancer types, and are therefore
    # unrepresentable in a cancer-agnostic table. See the note below.
    conflicts: list[tuple[str, str, str, str, str]] = []
    dropped: set[tuple[tuple[str, str], str]] = set()
    for row in _iter_dump_rows(tsv_text):
        gene = _pick_field(row, ("HUGO_SYMBOL", "GENE", "GENE_SYMBOL", "SYMBOL")).upper()
        alteration_raw = _pick_field(
            row,
            (
                "ALTERATION",
                "PROTEIN_CHANGE",
                "ALTERATION_NAME",
                "VARIANT",
                "MUTATION",
                "ALTERATIONTYPE",
            ),
        )
        level_raw = _pick_field(row, ("LEVEL", "ONCOKB_LEVEL", "EVIDENCE_LEVEL"))
        drugs_raw = _pick_field(row, ("DRUGS", "DRUG", "DRUG_NAME", "TREATMENT"))

        if not gene or not alteration_raw or not level_raw or not drugs_raw:
            continue

        alt_norm = _normalise_public_alteration(alteration_raw)
        level = _normalise_level_token(level_raw)
        if not alt_norm or level is None:
            continue
        if level not in _DUMP_ADMISSIBLE_LEVELS:
            # Investigational tiers are not admitted from the dump. LEVEL_3A,
            # 3B and 4 are compelling evidence for agents that are not
            # approved, and a table lookup presents them with the same weight
            # as standard of care.
            #
            # The clinical gate caught this. TP53 R248W is a negative control
            # with no approved therapy, and the dump carries
            # "TP53 R248W  Any Solid Tumor  LEVEL_3A  APR-246". Admitting it
            # put a discontinued investigational agent into a patient's top
            # three as a high-confidence recommendation.
            #
            # Investigational options belong to the repurposing tier, which
            # carries phase and approval status alongside them, not to an
            # actionability table that has neither. This costs three drug
            # pairs out of 218 in the shipped dump.
            #
            # Resistance levels are admitted deliberately: they are a safety
            # floor, never a recommendation (risk_analysis.md F1).
            continue

        key = (gene, alt_norm)
        if key not in parsed:
            parsed[key] = {}

        for drug in _split_drug_names(drugs_raw):
            previous = parsed[key].get(drug)
            if previous is not None and previous != level:
                resolved = _reconcile_cross_cancer_levels(previous, level)
                if resolved is not None:
                    # Same direction, different strength. Keeping the weaker
                    # level is the conservative read: the drug still surfaces,
                    # and it does not claim standard-of-care support in a cancer
                    # where only lower-tier evidence exists.
                    parsed[key][drug] = resolved
                    continue
                # The dump is one row per cancer type; this table has no cancer
                # dimension. The same gene, alteration and drug can therefore
                # arrive twice with opposite meanings:
                #
                #   BRAF V600E  Melanoma           LEVEL_1   Vemurafenib
                #   BRAF V600E  Colorectal Cancer  LEVEL_R1  Vemurafenib
                #
                # Last-write-wins turned vemurafenib for BRAF V600E into a
                # resistance marker, which would suppress a correct melanoma
                # recommendation. Picking the other way would claim a drug works
                # in colorectal where it does not.
                #
                # Neither is safe without the cancer context, so the conflicted
                # drug is dropped from the dump-derived table and the curated
                # entry answers instead. That table applies cancer context via
                # _apply_cancer_context_override; this one cannot.
                conflicts.append((gene, alt_norm, drug, previous, level))
                parsed[key].pop(drug, None)
                dropped.add((key, drug))
                continue
            if (key, drug) in dropped:
                continue
            parsed[key][drug] = level

    if conflicts:
        logger.warning(
            "[OncoKB] %d gene/alteration/drug entries disagree across cancer types "
            "and were dropped from the dump-derived table, because it has no cancer "
            "dimension to hold both. Example: %s %s %s is %s and %s. The curated "
            "table answers for these.",
            len(conflicts),
            *conflicts[0][:3],
            conflicts[0][3],
            conflicts[0][4],
        )
    parsed = {k: v for k, v in parsed.items() if v}
    return parsed


def _load_public_table_from_cache(cache_path: Path) -> dict[tuple[str, str], dict[str, str]]:
    if not cache_path.exists():
        return {}
    try:
        text = cache_path.read_text(encoding="utf-8")
        table = _parse_oncokb_public_dump_tsv(text)
        if table:
            logger.info(
                "[OncoKB] loaded %d entries from local cache: %s",
                len(table),
                cache_path,
            )
        elif text.strip():
            # A cache that exists and yields nothing is a broken cache, not an
            # absent one, and returning an empty table makes those two
            # indistinguishable. This file sat here parsing to zero rows while
            # the service reported only that the dump was unreachable.
            logger.warning(
                "[OncoKB] cache file %s is %d bytes and parsed to ZERO entries. "
                "It exists but cannot be read, which is not the same as missing. "
                "Expected columns Gene / Alteration / Level / Drug(s), separated "
                "by tabs or by runs of spaces.",
                cache_path,
                len(text),
            )
        return table
    except Exception as exc:
        logger.warning("[OncoKB] failed to load cache file %s: %s", cache_path, exc)
        return {}


def _write_public_table_cache(raw_tsv_text: str, cache_path: Path) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(raw_tsv_text, encoding="utf-8")
    except Exception as exc:
        logger.warning("[OncoKB] failed to write cache file %s: %s", cache_path, exc)


def _is_cache_fresh(cache_path: Path) -> bool:
    if not cache_path.exists():
        return False
    try:
        modified = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=timezone.utc)
        age = datetime.now(timezone.utc) - modified
        return age <= timedelta(days=_ONCOKB_CACHE_MAX_AGE_DAYS)
    except Exception:
        return False


def _download_public_oncokb_table() -> tuple[dict[tuple[str, str], dict[str, str]], str]:
    headers = {"Accept": "text/plain"}
    token = _get_oncokb_public_dump_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for url in _ONCOKB_PUBLIC_DUMP_URLS:
        try:
            response = httpx.get(url, headers=headers, timeout=_ONCOKB_PUBLIC_TIMEOUT)
            response.raise_for_status()
            text = response.text
            if "\t" not in text:
                raise ValueError("response does not look like a TSV dump")
            table = _parse_oncokb_public_dump_tsv(text)
            if not table:
                logger.warning("[OncoKB] URL succeeded but parsed no rows: %s", url)
                continue
            logger.info(
                "[OncoKB] downloaded and parsed %d actionable variant entries from %s",
                len(table),
                url,
            )
            return table, text
        except BaseException as exc:
            logger.warning("[OncoKB] failed URL %s (%s)", url, exc)

    logger.warning(
        "[OncoKB] all public dump URLs failed; continuing with cache/static fallback. "
        "See %s for manual download guidance.",
        _ONCOKB_PUBLIC_DUMP_FALLBACK_URL,
    )
    return {}, ""


# CIViC level A/B evidence, loaded as a capped supplement to the actionability
# table. See _load_civic_supplement.
_CIVIC_SUPPLEMENT_LEVEL = "LEVEL_3B"
_CIVIC_TSV = Path(__file__).resolve().parents[2] / "data" / "civic_evidence.tsv"
_CIVIC_SUPPLEMENT_LOADED = {"active": False, "pairs": 0, "genes": 0}


def get_civic_supplement_state() -> dict[str, object]:
    """Whether CIViC entries are currently in the actionability table."""
    return dict(_CIVIC_SUPPLEMENT_LOADED)


def _load_civic_supplement(path: Optional[Path] = None) -> dict[tuple[str, str], dict[str, str]]:
    """CIViC level A/B predictive evidence, as actionability-table entries.

    OncoKB's public dumps require a token this deployment may not have, and
    without one the table falls back to the undated built-in set. That mattered
    less when the ranker scored a broad repurposing pool. It matters more now
    that `candidate_pool_policy` defaults to evidence_first, because the table
    decides what is recommended wherever it has an answer.

    `data/civic_evidence.tsv` is a CIViC bulk export already in this repository,
    used only for live per-variant lookups and never loaded into the table.

    Three restrictions, each of which costs coverage on purpose:

      * Level A and B only. A is a validated association and B is clinical
        evidence; C, D and E are case study, preclinical and inferential, and
        loading those as actionable would inflate what the system claims
        relative to what it knows.
      * Predictive evidence with a Supports direction only. Diagnostic and
        prognostic entries say something real and say nothing about which drug
        to give.
      * Capped at LEVEL_3B regardless of CIViC's own rating. A CIViC A is not an
        FDA approval, and an entry that claimed LEVEL_1 would outrank genuine
        standard-of-care evidence in the ranker, where the OncoKB level carries
        the single largest weight.

    Entries never override OncoKB. The caller merges this as the base layer so
    anything already in the table wins.
    """
    import csv

    source = path or _CIVIC_TSV
    table: dict[tuple[str, str], dict[str, str]] = {}
    if not source.exists():
        logger.info("[civic] no bulk export at %s; supplement not loaded", source)
        return table

    genes: set[str] = set()
    try:
        with open(source, "r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh, delimiter="	"):
                if (row.get("evidence_type") or "").strip().lower() != "predictive":
                    continue
                if (row.get("evidence_direction") or "").strip().lower() != "supports":
                    continue
                if (row.get("evidence_level") or "").strip().upper()[:1] not in ("A", "B"):
                    continue
                profile = (row.get("molecular_profile") or "").strip().split()
                if len(profile) < 2:
                    continue
                gene = _normalise_gene(profile[0])
                alteration = _normalise_alteration(" ".join(profile[1:])).upper()
                if not gene or not alteration:
                    continue
                for drug in re.split(r"[;,]", row.get("therapies") or ""):
                    drug = drug.strip()
                    if not drug:
                        continue
                    table.setdefault((gene, alteration), {})[drug] = _CIVIC_SUPPLEMENT_LEVEL
                    genes.add(gene)
    except Exception as exc:
        logger.warning("[civic] supplement load failed: %s", exc)
        return {}

    _CIVIC_SUPPLEMENT_LOADED.update(
        {
            "active": bool(table),
            "pairs": sum(len(v) for v in table.values()),
            "genes": len(genes),
            "capped_at": _CIVIC_SUPPLEMENT_LEVEL,
            "source": source.name,
        }
    )
    logger.info(
        "[civic] supplement: %d gene-alteration keys, %d drug pairs across %d genes, "
        "all capped at %s",
        len(table), _CIVIC_SUPPLEMENT_LOADED["pairs"], len(genes), _CIVIC_SUPPLEMENT_LEVEL,
    )
    return table


# Drugs pulled from the market. The repository rules state plainly that a
# withdrawn drug must not be in the level table, and the curated entries
# respect that. The OncoKB dump does not: it still carries
# ("EGFR", "EXON20INSERTION") with
# mobocertinib at LEVEL_1, withdrawn by Takeda in November 2023 after EXHUME-1
# missed its endpoint. Every path that fills the table from a file merges
# through _merge_level_tables, so the rule is enforced there rather than in
# each caller, and a later refresh of the dump cannot put the drug back.
#
# Only drugs withdrawn for lack of benefit or for safety belong here. A drug
# withdrawn in one country for commercial reasons is a different question and
# is left to a human: see BACKLOG.md OO-52.
_WITHDRAWN_DRUGS: frozenset[str] = frozenset({"mobocertinib"})


def _drop_withdrawn(drugs: dict[str, str]) -> dict[str, str]:
    """Return `drugs` without any entry in _WITHDRAWN_DRUGS."""
    return {
        name: level
        for name, level in drugs.items()
        if name.strip().lower() not in _WITHDRAWN_DRUGS
    }


def _merge_level_tables(
    base: dict[tuple[str, str], dict[str, str]],
    incoming: dict[tuple[str, str], dict[str, str]],
) -> dict[tuple[str, str], dict[str, str]]:
    """Overlay `incoming` on `base`; incoming wins where both answer.

    Every caller passes a dump-derived table as `base` and the curated table as
    `incoming`, so the curated entry always wins and the dump fills gaps.

    That order is deliberate and does not depend on how fresh the dump is. The
    dump is one row per cancer type and this table has no cancer dimension, so
    any projection of it loses that context; the curated table keeps it, through
    _apply_cancer_context_override. A cancer-blind LEVEL_2 drawn from some other
    cancer must not overwrite a curated LEVEL_1, and a newer file does not make
    it less cancer-blind. Currency and cancer context are different properties,
    and only one of them is at stake in this merge.

    Briefly the paths disagreed: a stale cache merged underneath while a fresh
    one merged on top, so identical data produced different recommendations
    depending on the age of a file. That is not a property of the evidence.
    """
    merged: dict[tuple[str, str], dict[str, str]] = {
        k: _drop_withdrawn(v) for k, v in base.items()
    }
    for key, incoming_drugs in incoming.items():
        if not incoming_drugs:
            merged[key] = {}
            continue
        if key not in merged:
            merged[key] = {}
        merged[key].update(_drop_withdrawn(incoming_drugs))
    return merged


def _bootstrap_oncokb_public_table() -> None:
    global _LEVEL_TABLE
    cache_path = get_oncokb_cache_path()

    if _is_cache_fresh(cache_path):
        cached = _load_public_table_from_cache(cache_path)
        if cached:
            logger.info("[OncoKB] bootstrap path=fresh_cache")
            _LEVEL_TABLE = _merge_level_tables(cached, _LEVEL_TABLE)
            _record_evidence_provenance(PROVENANCE_FRESH_CACHE, cache_path)
            return

    downloaded, raw_tsv_text = _download_public_oncokb_table()
    if downloaded:
        logger.info("[OncoKB] bootstrap path=download")
        _LEVEL_TABLE = _merge_level_tables(downloaded, _LEVEL_TABLE)
        _write_public_table_cache(raw_tsv_text, cache_path)
        _record_evidence_provenance(PROVENANCE_DOWNLOAD)
        return

    # Before giving up on dated evidence: a cache past its freshness window is
    # still a real OncoKB dump with a date on it, and the built-in table has no
    # date at all. Preferring the undated table over a week-old real one is the
    # wrong way round, so a stale cache is used when the download fails and the
    # provenance says stale_cache rather than claiming currency.
    stale = _load_public_table_from_cache(cache_path)
    if stale:
        logger.warning(
            "[OncoKB] bootstrap path=stale_cache — the dump was unreachable and the "
            "cache is past its %d-day window, so actionability is dated but out of "
            "date. Preferred over the undated built-in table.",
            _ONCOKB_CACHE_MAX_AGE_DAYS,
        )
        # Curated first, dump second: the curated table applies cancer context
        # through _apply_cancer_context_override and this projection of the dump
        # cannot, so a cancer-blind LEVEL_2 must not overwrite a curated LEVEL_1.
        # The dump fills keys the curated table does not answer.
        _LEVEL_TABLE = _merge_level_tables(stale, _LEVEL_TABLE)
        _record_evidence_provenance(PROVENANCE_STALE_CACHE, cache_path)
        return

    # Degraded: undated hardcoded table. Warn, not info — this is the state in
    # which recommendations are produced from evidence of unknown age (F4).
    logger.warning(
        "[OncoKB] bootstrap path=static_fallback — the public dump was unreachable, "
        "so actionability comes from the built-in table, which has no version or date. "
        "Recommendations produced now must be reported as such."
    )
    _record_evidence_provenance(PROVENANCE_STATIC_FALLBACK)


def load_oncokb_flat_file() -> None:
    """Compatibility loader for standalone scripts expecting explicit bootstrap."""
    _bootstrap_oncokb_public_table()


def _apply_civic_supplement() -> None:
    """Merge CIViC level A/B under the existing table, if enabled.

    Merged as the BASE layer, so anything already in the table takes precedence.
    A curated OncoKB entry always beats a CIViC one for the same gene, alteration
    and drug; CIViC only fills keys nothing else answers.

    Off by default. This changes which drugs the engine can recommend, and
    `candidate_pool_policy` now makes the table decisive, so widening it is a
    deliberate act rather than a side effect of a config default.
    """
    global _LEVEL_TABLE
    if _CIVIC_SUPPLEMENT_LOADED.get("active"):
        return
    try:
        from config import settings

        if not getattr(settings, "civic_supplement_enabled", False):
            return
    except Exception:
        return

    supplement = _load_civic_supplement()
    if not supplement:
        return
    _LEVEL_TABLE = _merge_level_tables(supplement, _LEVEL_TABLE)


def ensure_oncokb_table_loaded(min_entries: int = 200) -> int:
    """Ensure OncoKB actionable table is sufficiently populated for offline scripts.

    Returns current actionable-variant table size after ensure.
    """
    global _LEVEL_TABLE
    cache_path = get_oncokb_cache_path()

    _apply_civic_supplement()

    if _is_cache_fresh(cache_path):
        logger.info("[OncoKB] ensure path=fresh_cache")
        cached = _load_public_table_from_cache(cache_path)
        if cached:
            _LEVEL_TABLE = _merge_level_tables(cached, _LEVEL_TABLE)
            _record_evidence_provenance(PROVENANCE_FRESH_CACHE, cache_path)
            return len(_LEVEL_TABLE)
        logger.info("[OncoKB] ensure fresh cache unreadable; will download")

    logger.info("[OncoKB] ensure path=download_attempt")
    downloaded, raw_tsv_text = _download_public_oncokb_table()
    if downloaded:
        _LEVEL_TABLE = _merge_level_tables(downloaded, _LEVEL_TABLE)
        _write_public_table_cache(raw_tsv_text, cache_path)
        _record_evidence_provenance(PROVENANCE_DOWNLOAD)
        return len(_LEVEL_TABLE)

    # A cache past its freshness window is still a dated OncoKB dump, and the
    # built-in table has no date at all. See the same branch in
    # _bootstrap_oncokb_public_table.
    stale = _load_public_table_from_cache(cache_path)
    if stale:
        logger.warning(
            "[OncoKB] ensure path=stale_cache — the dump was unreachable and the "
            "cache is past its %d-day window, so actionability is dated but out "
            "of date. Preferred over the undated built-in table.",
            _ONCOKB_CACHE_MAX_AGE_DAYS,
        )
        # Curated first, dump second: the curated table applies cancer context
        # through _apply_cancer_context_override and this projection of the dump
        # cannot, so a cancer-blind LEVEL_2 must not overwrite a curated LEVEL_1.
        # The dump fills keys the curated table does not answer.
        _LEVEL_TABLE = _merge_level_tables(stale, _LEVEL_TABLE)
        _record_evidence_provenance(PROVENANCE_STALE_CACHE, cache_path)
        return len(_LEVEL_TABLE)

    logger.warning(
        "[OncoKB] ensure path=static_fallback (table_size=%d, min_entries=%d) — "
        "undated built-in table; any result derived from it must say so",
        len(_LEVEL_TABLE),
        int(min_entries),
    )
    _record_evidence_provenance(PROVENANCE_STATIC_FALLBACK)
    return len(_LEVEL_TABLE)


_bootstrap_oncokb_public_table()


# Gene symbol aliases, so a report naming a gene the way clinicians name it
# reaches evidence keyed on the HGNC-approved symbol.
#
# WHY: the table keys on approved symbols, and nothing normalised the incoming
# symbol, so "HER2 Amplification" returned nothing while "ERBB2 Amplification"
# returned 8 drugs including trastuzumab. HER2 is how HER2 status is written in
# essentially every breast and gastric pathology report, so this is not an edge
# case. A sweep of 29 common legacy symbols found 26 completely unreachable
# (scripts/audit_gene_symbols.py).
#
# These are HGNC previous and alias symbols, a naming fact, not a clinical
# claim. Ambiguous ones are deliberately left out: SNF2 maps to more than one
# gene, and TEP1 is both a PTEN alias and a distinct gene in its own right, so
# neither is listed. Keys are stored already normalised, meaning uppercase with
# hyphens, spaces, dots and slashes removed, so "HER-2", "HER2/neu" and "c-KIT"
# all arrive here as HER2, HER2NEU and CKIT.
_GENE_ALIASES: dict[str, str] = {
    # ERBB family
    "HER1": "EGFR", "ERBB1": "EGFR",
    "HER2": "ERBB2", "HER2NEU": "ERBB2", "NEU": "ERBB2", "NGL": "ERBB2",
    "HER3": "ERBB3", "HER4": "ERBB4",
    # Receptor tyrosine kinases
    "CKIT": "KIT", "CD117": "KIT", "SCFR": "KIT",
    "CMET": "MET", "HGFR": "MET",
    "FLT3": "FLT3", "CD135": "FLT3",
    "TRKA": "NTRK1", "TRKB": "NTRK2", "TRKC": "NTRK3",
    "CD246": "ALK",
    # RAS/RAF
    "KRAS2": "KRAS", "CMYC": "MYC",
    # Tumour suppressors
    "P53": "TP53",
    "LKB1": "STK11",
    "P16": "CDKN2A", "INK4A": "CDKN2A", "CDKN2": "CDKN2A", "MTS1": "CDKN2A",
    "MMAC1": "PTEN",
    "BRG1": "SMARCA4",
    "BAF250A": "ARID1A",
    "RB": "RB1",
    # Chromatin / fusion partners
    "MLL": "KMT2A", "HRX": "KMT2A", "ALL1": "KMT2A",
    # Immune checkpoint
    "PDL1": "CD274", "B7H1": "CD274",
    "PD1": "PDCD1",
    # Kinases written without their numeric suffix. Bare ABL conventionally
    # means ABL1; ABL2 is always written out, so this is not ambiguous.
    "ABL": "ABL1",
}


_table_genes_cache: tuple[int, frozenset[str]] = (-1, frozenset())


def _known_table_genes() -> frozenset[str]:
    """Gene symbols the evidence table currently keys on.

    Recomputed when the table changes size, since load_oncokb_flat_file() can
    extend it at runtime.
    """
    global _table_genes_cache
    size = len(_LEVEL_TABLE)
    if _table_genes_cache[0] != size:
        _table_genes_cache = (size, frozenset(g for (g, _alt) in _LEVEL_TABLE))
    return _table_genes_cache[1]


def _normalise_gene(gene: str) -> str:
    """Uppercase a gene symbol, then resolve HGNC aliases.

    Handles the punctuation clinicians actually type: HER-2, HER2/neu, c-KIT,
    K-RAS, PD-L1.

    A symbol that already keys the table is returned untouched, before any
    punctuation is stripped. Some HGNC-approved symbols do contain a hyphen:
    the histone genes were renamed in 2021, so H3F3A is now H3-3A. Stripping
    punctuation unconditionally turned that into H33A and silently broke
    H3-3A K27M, the defining alteration of diffuse midline glioma.
    """
    raw = (gene or "").strip().upper()
    if raw in _known_table_genes():
        return raw
    key = re.sub(r"[\-_ ./]", "", raw)
    return _GENE_ALIASES.get(key, key)


# Aliases so variant strings from VCF INFO fields match table keys
_ALTERATION_ALIASES: dict[str, str] = {
    # exon 19 deletion various representations
    "e746_a750del": "e746a750del",
    "exon19deletion": "exon19del",
    # fusion aliases
    "eml4alk": "eml4-alk",
    "kif5bret": "kif5b-ret",
    "fgfr2pphln1": "fgfr2-pphln1",
    "ros1fusion": "fusion",
    "cd74ros1": "cd74-ros1",
    # exon skip aliases
    "exon14skipping": "exon14skip",
    "d14del": "exon14skip",
    "ex14": "exon14skip",
    "exon14": "exon14skip",
    # exon 11 aliases (KIT GIST)
    "ex11": "exon11mut",
    "exon11": "exon11mut",
    "ex11del": "exon11del",
    "exon11deletion": "exon11del",
    # exon 19 aliases (EGFR)
    "ex19del": "exon19del",
    "exon19": "exon19del",
    # exon 20 insertion aliases (EGFR, ERBB2)
    # "Exon 20 insertion" is how a report writes it, and without these it
    # normalises to "exon20insertion", misses the curated entry, and is
    # answered by the dump-derived table instead. That table still lists
    # mobocertinib, withdrawn in 2023, and holds neither sunvozertinib nor
    # the resistance flags for the classical TKIs.
    "exon20insertion": "exon20ins",
    "exon20insertions": "exon20ins",
    "ex20ins": "exon20ins",
    "ex20insertion": "exon20ins",
    "exon20": "exon20ins",
    "exon20insertionmutation": "exon20ins",
    # Hyphenated names lose their hyphen during normalisation — restore via alias
    # (normalise_alteration strips '-' so "BCR-ABL1" → "bcrabl1" etc.)
    "bcrabl1": "bcr-abl1",
    "msih": "msi-h",
    "tmbhigh": "tmb-high",
    "v600ecrc": "v600e-crc",
    # generic loss/truncation harmonization for tumour-suppressor style cases
    "trunc": "truncation",
    "truncated": "truncation",
    # Copy-number word forms. These are spellings of the same call, not
    # different calls. cBioPortal's CNA export writes HOMDEL and its UI labels
    # that same value "Deep Deletion"; pathology reports say "HER2 amplified"
    # rather than "ERBB2 Amplification". Every one of these resolved to nothing
    # before, across all 26 genes carrying amplification evidence and all 5
    # carrying deletion evidence (scripts/audit_cnv_reachability.py).
    "amplified": "amplification",
    "deleted": "deletion",
    # Immunohistochemistry phrasing for loss of protein expression. Reports say
    # "MLH1 absent" or "mismatch repair deficient" far more often than "loss of
    # expression", and only the last of those resolved. Matters because dMMR is
    # a tumour-agnostic pembrolizumab indication. These map to the expression
    # bucket, so they resolve only for genes that carry one and return nothing
    # elsewhere, exactly as before.
    "absent": "lossofexpression",
    "deficient": "lossofexpression",
    "ihcloss": "lossofexpression",
    "lossbyihc": "lossofexpression",
    "homdel": "homozygousdeletion",
    "deepdeletion": "homozygousdeletion",
    # Deliberately NOT aliased to amplification: "gain", "copy number gain".
    # A low-level copy gain, typically 3 to 4 copies, is a different call from
    # a high-level amplification and does not carry the same evidence. ERBB2
    # gain does not qualify a patient for trastuzumab the way ERBB2
    # amplification does. Collapsing the two would convert a non-actionable
    # result into an actionable one, so returning nothing is the correct
    # answer here rather than a gap to be closed.
    # ALK fusion aliases (hyphen stripped by normalisation)
    "cltcalk": "cltc-alk",
    "npm1alk": "npm1-alk",
    "tpm3alk": "tpm3-alk",
    # ROS1 fusion aliases
    "ezrros1": "ezr-ros1",
    "gopcros1": "gopc-ros1",
    "slc34a2ros1": "slc34a2-ros1",
    "tpm3ros1": "tpm3-ros1",
    # RET fusion aliases
    "ccdc6ret": "ccdc6-ret",
    "ncoa4ret": "ncoa4-ret",
    # APL / haematological fusion aliases
    "pmlrara": "pml-rara",
    "rarapml": "pml-rara",      # reverse-orientation alias
    # NTRK fusion aliases
    "etv6ntrk3": "etv6-ntrk3",
    "tpm3ntrk1": "tpm3-ntrk1",
    "tprntrk1": "tpr-ntrk1",
    "strnntrk2": "strn-ntrk2",
    # FGFR fusion aliases — hyphen stripped by normalisation
    "fgfr2bicc1": "fusion",      # FGFR2-BICC1 ICC/CCA fusion → resolves to FGFR2 FUSION
    "fgfr2pphln1": "fusion",     # FGFR2-PPHLN1 (already existed — kept)
    "fgfr3tacc3": "fusion",      # FGFR3-TACC3 UC/glioblastoma fusion → resolves to FGFR3 FUSION
    "fgfr2ahcyl1": "fusion",     # FGFR2-AHCYL1 (ICC)
    "fgfr2casp7": "fusion",      # FGFR2-CASP7 (ICC)
    # KMT2A (MLL) rearrangement aliases — menin inhibitor target (revumenib FDA Dec 2023)
    "kmt2aaff1": "rearrangement",    # t(4;11) — most common in infant ALL/AML
    "kmt2amllt3": "rearrangement",   # t(9;11) — common in AML
    "kmt2amllt10": "rearrangement",  # t(10;11)
    "kmt2amllt1": "rearrangement",   # t(11;19)
    "kmt2arearranged": "rearrangement",
    # BRCA truncating frameshift aliases → resolve to the BRCA PARP-i evidence.
    # These previously mapped to "truncation", but the table key is "TRUNCATING",
    # so every one of them resolved to a non-existent key and returned nothing.
    # The _is_brca_truncating detector now covers these generically; the aliases
    # are kept (spelled correctly) as explicit documentation of known variants.
    "q1395fs": "truncating",     # BRCA1 Q1395fs — pathogenic truncating frameshift
    "q1429fs": "truncating",     # BRCA1 Q1429fs
    "e1143fs": "truncating",     # BRCA2 E1143fs
    "s1982fs": "truncating",     # BRCA2 S1982fs (6174delT); comment previously said BRCA1
}


# Cancer-context overrides for known indication-specific behaviour.
#
# Mode semantics:
#   - replace: use only the listed context drugs for this gene/variant/tumour
#              context (plus any resistance entries that may already exist).
#   - merge:   add/override the listed context drugs on top of base evidence.
_CANCER_CONTEXT_OVERRIDES: dict[tuple[str, str, str], dict[str, object]] = {
    # NSCLC EGFR sensitising context: prioritise established 1G/2G/3G set.
    (
        "EGFR",
        "L858R",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "osimertinib": "LEVEL_1",
            "erlotinib": "LEVEL_1",
            "gefitinib": "LEVEL_1",
            "afatinib": "LEVEL_1",
        },
    },
    (
        "EGFR",
        "EXON19DEL",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "osimertinib": "LEVEL_1",
            "erlotinib": "LEVEL_1",
            "gefitinib": "LEVEL_1",
            "afatinib": "LEVEL_2",    # 2nd-gen; preferred 1st-line are osimertinib/erlotinib/gefitinib
        },
    },
    # HNSCC context differs from NSCLC EGFR prescribing patterns in this benchmark.
    (
        "EGFR",
        "L858R",
        "HNSCC",
    ): {
        "mode": "replace",
        "drugs": {
            "cetuximab": "LEVEL_2",
            "afatinib": "LEVEL_2",
            "panitumumab": "LEVEL_3A",
        },
    },
    # Pediatric ALK-mutant neuroblastoma context.
    (
        "ALK",
        "F1174L",
        "NEUROBLASTOMA",
    ): {
        "mode": "merge",
        "drugs": {
            "crizotinib": "LEVEL_2",
            "lorlatinib": "LEVEL_2",
        },
    },
    # HIF2A-driven RCC context.
    (
        "HIF2A",
        "ACTIVATION",
        "RCC",
    ): {
        "mode": "merge",
        "drugs": {
            "belzutifan": "LEVEL_1",
        },
    },
    (
        "HIF2A",
        "V155L",
        "RCC",
    ): {
        "mode": "merge",
        "drugs": {
            "belzutifan": "LEVEL_1",
        },
    },
    # Endometrial PTEN-loss / mTOR-axis context.
    (
        "PTEN",
        "TRUNCATION",
        "ENDOMETRIAL",
    ): {
        "mode": "merge",
        "drugs": {
            "everolimus": "LEVEL_3A",
            "temsirolimus": "LEVEL_3A",
        },
    },
    # Gastric HER2 context: prioritise established gastric evidence set.
    (
        "ERBB2",
        "AMPLIFICATION",
        "GASTRIC",
    ): {
        "mode": "replace",
        "drugs": {
            "trastuzumab": "LEVEL_1",
            "trastuzumab deruxtecan": "LEVEL_1",
        },
    },
    # Breast HER2 context: prioritise canonical approved stack, avoid noisy extras.
    (
        "ERBB2",
        "AMPLIFICATION",
        "BREAST",
    ): {
        "mode": "replace",
        "drugs": {
            "trastuzumab": "LEVEL_1",
            "trastuzumab deruxtecan": "LEVEL_1",
            "pertuzumab": "LEVEL_1",
            "tucatinib": "LEVEL_1",
            "lapatinib": "LEVEL_1",
        },
    },
    # BRAF V600E melanoma context: keep clinically standard combination set near top.
    (
        "BRAF",
        "V600E",
        "MELANOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "dabrafenib": "LEVEL_1",
            "trametinib": "LEVEL_1",
            "vemurafenib": "LEVEL_1",
        },
    },
    # BRAF V600E CRC context (BEACON-CRC, BREAKWATER): encorafenib+cetuximab is the labelled regimen; binimetinib is not part of the label.
    # Melanoma monotherapy agents (vemurafenib, dabrafenib) have poor efficacy in CRC.
    (
        "BRAF",
        "V600E",
        "COLORECTAL",
    ): {
        "mode": "replace",
        "drugs": {
            "encorafenib": "LEVEL_1",
            "binimetinib": "LEVEL_3A",
            "cetuximab": "LEVEL_1",
        },
    },
    # Pediatric LGG context: approved combination should dominate ordering.
    (
        "BRAF",
        "V600E",
        "PEDS_GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "dabrafenib": "LEVEL_1",
            "trametinib": "LEVEL_1",
        },
    },
    # DLBCL BCL2 amplification context.
    (
        "BCL2",
        "AMPLIFICATION",
        "DLBCL",
    ): {
        "mode": "merge",
        "drugs": {
            "venetoclax": "LEVEL_3A",
        },
    },
    # IDH1-mutant glioma context.
    # Vorasidenib has the glioma-specific FDA approval (INDIGO trial, 2023, grade 2 glioma).
    # Ivosidenib is approved for IDH1-mutant AML and cholangiocarcinoma only — it has NO
    # glioma approval. Ranking ivosidenib above vorasidenib in glioma is clinically wrong.
    (
        "IDH1",
        "R132H",
        "GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "vorasidenib": "LEVEL_1",
            "ivosidenib": "LEVEL_2",  # off-label; no glioma trial; AML/cholangio only
        },
    },
    (
        "IDH1",
        "R132C",
        "GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "vorasidenib": "LEVEL_1",
            "ivosidenib": "LEVEL_2",
        },
    },
    # IDH1-mutant AML context.
    # Ivosidenib (AG221) FDA-approved for IDH1-mutant AML (2018); olutasidenib also approved.
    # Azacitidine + ivosidenib combination (AGILE trial) is standard front-line in eligible patients.
    # Venetoclax + azacitidine is standard for AML regardless of IDH1 status.
    (
        "IDH1",
        "R132H",
        "AML",
    ): {
        "mode": "merge",
        "drugs": {
            "ivosidenib": "LEVEL_1",
            "azacitidine": "LEVEL_1",   # AGILE trial: ivosidenib + azacitidine FDA-approved combo
            "venetoclax": "LEVEL_1",    # standard AML induction partner
            "olutasidenib": "LEVEL_2",  # FDA-approved 2022; less established than ivosidenib in combo
        },
    },
    (
        "IDH1",
        "R132C",
        "AML",
    ): {
        "mode": "merge",
        "drugs": {
            "ivosidenib": "LEVEL_1",
            "azacitidine": "LEVEL_1",
            "venetoclax": "LEVEL_1",
            "olutasidenib": "LEVEL_2",
        },
    },
    # BRCA-mutant breast cancer context.
    # Olaparib (OlympiAD, OlympiA) and Talazoparib (EMBRACA) have dedicated
    # breast-specific FDA approvals for gBRCA1/2 HER2-negative disease.
    # Niraparib failed its breast-cancer trial (BRAVO, 2022) and has no
    # breast-specific label; Rucaparib has no breast indication.
    (
        "BRCA1",
        "PATHOGENIC",
        "BREAST",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "talazoparib": "LEVEL_1",
            "niraparib": "LEVEL_2",
            "rucaparib": "LEVEL_2",
        },
    },
    (
        "BRCA2",
        "PATHOGENIC",
        "BREAST",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "talazoparib": "LEVEL_1",
            "niraparib": "LEVEL_2",
            "rucaparib": "LEVEL_2",
        },
    },
    # BRCA1/2 pancreatic cancer context: olaparib is FDA-approved (POLO trial).
    (
        "BRCA1",
        "PATHOGENIC",
        "PANCREATIC",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "rucaparib": "LEVEL_2",
            "niraparib": "LEVEL_2",
        },
    },
    (
        "BRCA2",
        "PATHOGENIC",
        "PANCREATIC",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "rucaparib": "LEVEL_2",
            "niraparib": "LEVEL_2",
        },
    },
    # VHL RCC context: belzutifan approved 2023 for advanced ccRCC.
    (
        "VHL",
        "MUTATION",
        "RCC",
    ): {
        "mode": "merge",
        "drugs": {
            "belzutifan": "LEVEL_1",
        },
    },
    (
        "VHL",
        "LOSS",
        "RCC",
    ): {
        "mode": "merge",
        "drugs": {
            "belzutifan": "LEVEL_1",
        },
    },
    # SMO/PTCH1 BCC context: both hedgehog inhibitors FDA-approved.
    (
        "SMO",
        "MUTATION",
        "BCC",
    ): {
        "mode": "replace",
        "drugs": {
            "vismodegib": "LEVEL_1",
            "sonidegib": "LEVEL_1",
        },
    },
    (
        "PTCH1",
        "LOSS",
        "BCC",
    ): {
        "mode": "replace",
        "drugs": {
            "vismodegib": "LEVEL_1",
            "sonidegib": "LEVEL_1",
        },
    },
    # Uveal melanoma — tebentafusp for GNAQ/GNA11 Q209 mutations.
    (
        "GNAQ",
        "Q209L",
        "UVEAL_MELANOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "tebentafusp": "LEVEL_1",
        },
    },
    (
        "GNAQ",
        "Q209P",
        "UVEAL_MELANOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "tebentafusp": "LEVEL_1",
        },
    },
    (
        "GNA11",
        "Q209L",
        "UVEAL_MELANOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "tebentafusp": "LEVEL_1",
        },
    },
    # HNSCC HRAS context: tipifarnib removed (not FDA-approved; investigational only).
    # Medullary thyroid cancer RET context.
    (
        "RET",
        "C634F",
        "MTC",
    ): {
        "mode": "replace",
        "drugs": {
            "selpercatinib": "LEVEL_1",
            "vandetanib": "LEVEL_1",
            "cabozantinib": "LEVEL_1",
        },
    },
    (
        "RET",
        "C634R",
        "MTC",
    ): {
        "mode": "replace",
        "drugs": {
            "selpercatinib": "LEVEL_1",
            "vandetanib": "LEVEL_1",
            "cabozantinib": "LEVEL_1",
        },
    },
    (
        "RET",
        "M918T",
        "MTC",
    ): {
        "mode": "replace",
        "drugs": {
            "selpercatinib": "LEVEL_1",
            "vandetanib": "LEVEL_1",
            "cabozantinib": "LEVEL_1",
        },
    },
    # EZH2 follicular lymphoma context.
    (
        "EZH2",
        "Y646N",
        "FOLLICULAR_LYMPHOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "tazemetostat": "LEVEL_3B",
        },
    },
    (
        "EZH2",
        "Y646F",
        "FOLLICULAR_LYMPHOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "tazemetostat": "LEVEL_3B",
        },
    },
    # PIK3CA breast cancer context.
    (
        "PIK3CA",
        "E545K",
        "BREAST",
    ): {
        "mode": "replace",
        "drugs": {
            "alpelisib": "LEVEL_1",
            "inavolisib": "LEVEL_1",
            "capivasertib": "LEVEL_1",  # CAPItello-291: FDA-approved for any PIK3CA-altered HR+/HER2- mBC
        },
    },
    (
        "PIK3CA",
        "H1047L",
        "BREAST",
    ): {
        "mode": "replace",
        "drugs": {
            "alpelisib": "LEVEL_1",
            "inavolisib": "LEVEL_1",
            "capivasertib": "LEVEL_1",  # CAPItello-291 covers H1047L
        },
    },
    # EGFR uncommon mutation NSCLC context.
    (
        "EGFR",
        "G719A",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "afatinib": "LEVEL_2",
            "osimertinib": "LEVEL_2",
        },
    },
    (
        "EGFR",
        "G719S",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "afatinib": "LEVEL_2",
            "osimertinib": "LEVEL_2",
        },
    },
    (
        "EGFR",
        "G719C",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "afatinib": "LEVEL_2",
            "osimertinib": "LEVEL_2",
        },
    },
    (
        "EGFR",
        "L861Q",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "afatinib": "LEVEL_2",
            "osimertinib": "LEVEL_2",
        },
    },
    (
        "EGFR",
        "S768I",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "afatinib": "LEVEL_2",
            "osimertinib": "LEVEL_2",
        },
    },

    # ── KRAS G12C NSCLC context — exclude CRC-only agents ───────────────────
    # Cetuximab & panitumumab are NOT indicated for NSCLC; they are KRAS-WT CRC
    # drugs repurposed in combination for CRC-specific KRAS G12C combos.
    # Override removes them from NSCLC results.
    (
        "KRAS",
        "G12C",
        "NSCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "sotorasib": "LEVEL_1",
            "adagrasib": "LEVEL_1",
            "divarasib": "LEVEL_3A",  # GDC-6036; phase 2 in NSCLC (not FDA-approved)
        },
    },

    # ── KRAS G12C COLORECTAL context ─────────────────────────────────────────
    # Sotorasib+panitumumab FDA-approved January 2025 for KRAS G12C CRC (CodeBreaK 300).
    # The accelerated approval of adagrasib+cetuximab was withdrawn on 1 September 2026
    # after KRYSTAL-10 missed its PFS and OS endpoints, so cetuximab is no longer LEVEL_1.
    (
        "KRAS",
        "G12C",
        "COLORECTAL",
    ): {
        "mode": "replace",
        "drugs": {
            "sotorasib": "LEVEL_1",
            "adagrasib": "LEVEL_1",
            "panitumumab": "LEVEL_1",   # sotorasib+panitumumab (CodeBreaK 300, FDA January 2025)
            "cetuximab": "LEVEL_2",     # adagrasib+cetuximab approval withdrawn September 2026
        },
    },

    # ── BRCA1/2 prostate cancer context ──────────────────────────────────────
    # Olaparib and rucaparib both FDA-approved for mCRPC with BRCA mutations.
    # PROfound 2020: olaparib L1 for BRCA1/2 and other HRR genes.
    # TRITON3: rucaparib L1 for BRCA1/2 mCRPC.
    # Niraparib (MAGNITUDE): approved with abiraterone in HRR+.
    (
        "BRCA1",
        "PATHOGENIC",
        "PROSTATE",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "rucaparib": "LEVEL_1",
            "niraparib": "LEVEL_2",
        },
    },
    (
        "BRCA2",
        "PATHOGENIC",
        "PROSTATE",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "rucaparib": "LEVEL_1",
            "niraparib": "LEVEL_2",
            "talazoparib": "LEVEL_2",  # TALAPRO-2 with enzalutamide
        },
    },

    # ── IDH2 glioma context ───────────────────────────────────────────────────
    # Vorasidenib (INDIGO, 2023) is approved for IDH1/IDH2-mutant grade 2 glioma.
    # Enasidenib has AML/MDS approval but NOT glioma-specific approval.
    (
        "IDH2",
        "R172K",
        "GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "vorasidenib": "LEVEL_1",
            "enasidenib": "LEVEL_2",    # off-label; approved for AML only
        },
    },
    (
        "IDH2",
        "R172W",
        "GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "vorasidenib": "LEVEL_1",
            "enasidenib": "LEVEL_2",
        },
    },
    (
        "IDH2",
        "R172G",
        "GLIOMA",
    ): {
        "mode": "replace",
        "drugs": {
            "vorasidenib": "LEVEL_1",
            "enasidenib": "LEVEL_2",
        },
    },

    # ── ATM prostate cancer context ───────────────────────────────────────────
    # PROfound enrolled ATM + other HRR gene cohort B — L2 outside of BRCA context.
    # Olaparib showed activity in ATM-mutant CRPC (cohort B of PROfound).
    (
        "ATM",
        "PATHOGENIC",
        "PROSTATE",
    ): {
        "mode": "replace",
        "drugs": {
            "olaparib": "LEVEL_1",
            "rucaparib": "LEVEL_2",
            "niraparib": "LEVEL_2",
        },
    },

    # ── MSI-H / dMMR colorectal context ──────────────────────────────────────
    # Nivolumab + ipilimumab FDA-approved for dMMR/MSI-H CRC (CheckMate 142 and 8HW).
    # Already have pembrolizumab L1 for all MSI-H; adding nivolumab+ipilimumab emphasis.
    (
        "MLH1",
        "MSI-H",
        "COLORECTAL",
    ): {
        "mode": "replace",
        "drugs": {
            "pembrolizumab": "LEVEL_1",
            "nivolumab": "LEVEL_1",
            "ipilimumab": "LEVEL_2",    # active as combo with nivolumab; lower single-agent activity
            "dostarlimab": "LEVEL_1",
        },
    },
    (
        "MSH2",
        "MSI-H",
        "COLORECTAL",
    ): {
        "mode": "merge",
        "drugs": {
            "nivolumab": "LEVEL_1",
            "ipilimumab": "LEVEL_2",
        },
    },

    # ── CLDN18 gastric/GEJ context ────────────────────────────────────────────
    # Zolbetuximab (VYLOY) FDA-approved Oct 2024 for CLDN18.2-positive gastric/GEJ
    # adenocarcinoma, 1L in combination with FOLFOX or CAPOX.
    # Trastuzumab adds L1 for HER2+ subset — but most CLDN18.2+ patients are HER2-negative.
    (
        "CLDN18",
        "OVEREXPRESSION",
        "GASTRIC",
    ): {
        "mode": "replace",
        "drugs": {
            "zolbetuximab": "LEVEL_1",
            "pembrolizumab": "LEVEL_2",   # nivolumab checkmate 649 approved regardless of CLDN18 status
        },
    },
    (
        "CLDN18",
        "OVEREXPRESSION",
        "GEJ",
    ): {
        "mode": "replace",
        "drugs": {
            "zolbetuximab": "LEVEL_1",
            "pembrolizumab": "LEVEL_2",
        },
    },

    # ── DLL3 SCLC context ─────────────────────────────────────────────────────
    # Tarlatamab (Imdelltra) FDA-approved May 2024 for DLL3-expressing SCLC
    # after ≥2 prior lines including platinum-based chemotherapy.
    # DLL3 is essentially universally expressed in SCLC — this context adds
    # specificity to avoid returning tarlatamab outside of SCLC.
    (
        "DLL3",
        "OVEREXPRESSION",
        "SCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "tarlatamab": "LEVEL_1",
            "topotecan": "LEVEL_2",    # standard 2L SCLC chemotherapy (context reference)
        },
    },
    (
        "DLL3",
        "EXPRESSION",
        "SCLC",
    ): {
        "mode": "replace",
        "drugs": {
            "tarlatamab": "LEVEL_1",
        },
    },

    # ── FOLR1 ovarian cancer context ──────────────────────────────────────────
    # Mirvetuximab soravtansine (Elahere) FDA full approval Oct 2023 (MIRASOL)
    # for FRα-high platinum-resistant ovarian cancer after 1-3 prior regimens.
    # "High" expression = ≥50% of cells ≥2+ by IHC (Ventana SP213 assay).
    (
        "FOLR1",
        "OVEREXPRESSION",
        "OVARIAN",
    ): {
        "mode": "replace",
        "drugs": {
            "mirvetuximab soravtansine": "LEVEL_1",
            "olaparib": "LEVEL_2",       # BRCA-wild-type patients may still have HRD benefit
            "niraparib": "LEVEL_2",
        },
    },
    (
        "FOLR1",
        "HIGH",
        "OVARIAN",
    ): {
        "mode": "replace",
        "drugs": {
            "mirvetuximab soravtansine": "LEVEL_1",
        },
    },
}


def _normalise_cancer_context(cancer_type: Optional[str]) -> Optional[str]:
    if not cancer_type:
        return None
    s = str(cancer_type).strip().lower()
    if ("non-small cell lung" in s) or ("nsclc" in s):
        return "NSCLC"
    # Registries name the histology, not the NSCLC umbrella. TCGA's own strings
    # are "Lung adenocarcinoma" (LUAD) and "Lung squamous cell carcinoma"
    # (LUSC), and neither matched, so every EGFR, ALK and KRAS context override
    # silently failed to fire for the entire lung cohort.
    #
    # Small cell is deliberately excluded: SCLC is a separate context with
    # different treatment, so routing it here would be an actively wrong answer
    # rather than a missing one. The non-small-cell case has already returned
    # above, so any "small cell" reaching this line is genuinely SCLC. The test
    # matches on "small cell" rather than "small cell lung" because word order
    # varies: "Lung small cell carcinoma" slipped through the narrower guard.
    if "lung" in s and "small cell" not in s:
        return "NSCLC"
    if s in ("luad", "lusc"):
        return "NSCLC"
    if "breast" in s:
        return "BREAST"
    # Triple-negative is a receptor subtype of breast cancer, and the string
    # often arrives without the word "breast" at all.
    if "tnbc" in s:
        return "BREAST"
    if "gastric" in s or "stomach" in s:
        return "GASTRIC"
    if "gastroesophageal" in s or "gastro-esophageal" in s or " gej" in s or s.startswith("gej"):
        return "GEJ"
    if ("pediatric" in s or "paediatric" in s) and "glioma" in s:
        return "PEDS_GLIOMA"
    if "glioma" in s or "glioblastoma" in s or "gbm" in s:
        return "GLIOMA"
    if ("uveal melanoma" in s) or ("choroidal melanoma" in s) or ("ocular melanoma" in s):
        return "UVEAL_MELANOMA"
    if "melanoma" in s:
        return "MELANOMA"
    if ("head and neck" in s) or ("oral" in s):
        return "HNSCC"
    if "endometr" in s:
        return "ENDOMETRIAL"
    if "neuroblastoma" in s:
        return "NEUROBLASTOMA"
    if (("renal" in s) and ("adrenal" not in s)) or ("rcc" in s):
        return "RCC"
    if ("diffuse large b" in s) or ("dlbcl" in s):
        return "DLBCL"
    if ("follicular lymphoma" in s) or ("fl " in s and "lymphoma" in s):
        return "FOLLICULAR_LYMPHOMA"
    if ("basal cell" in s) or ("bcc" in s):
        return "BCC"
    if ("medullary thyroid" in s) or ("mtc" in s and "thyroid" in s):
        return "MTC"
    if ("anaplastic large cell" in s) or ("alcl" in s):
        return "ALCL"
    if ("waldenstrom" in s) or ("wm" in s and "macroglobulin" in s):
        return "WM"
    if ("uveal melanoma" in s) or ("choroidal melanoma" in s) or ("ocular melanoma" in s):
        return "UVEAL_MELANOMA"
    if ("hnscc" in s) or ("squamous" in s and ("head" in s or "neck" in s)):
        return "HNSCC"
    if "cholangiocarcinoma" in s or ("biliary" in s and "tract" in s):
        return "CHOLANGIO"
    if "myelofibrosis" in s or (" mf" == s[-3:]) or s.endswith("mf"):
        return "MYELOFIBROSIS"
    if "polycythemia vera" in s or ("pv" == s[-2:]):
        return "POLYCYTHEMIA_VERA"
    if ("colorectal" in s) or ("colon" in s) or ("rectal" in s) or ("crc" in s):
        return "COLORECTAL"
    if "ovarian" in s or "ovary" in s:
        return "OVARIAN"
    if ("acute myeloid" in s) or (" aml" in s) or s.startswith("aml"):
        return "AML"
    if "pancreatic" in s or "pancreas" in s or "pdac" in s:
        return "PANCREATIC"
    if "prostate" in s or "crpc" in s or "mcrpc" in s:
        return "PROSTATE"
    if "diffuse midline glioma" in s or ("dmg" in s and "glioma" in s):
        return "DIFFUSE_MIDLINE_GLIOMA"
    if "low grade glioma" in s or "low-grade glioma" in s or ("lgg" in s):
        return "LOW_GRADE_GLIOMA"
    if "bladder" in s or "urothelial" in s:
        return "BLADDER"
    if "hepatocellular" in s or (" hcc" in s) or s.startswith("hcc"):
        return "HCC"
    # Word order varies between registries: "Small cell lung carcinoma" and
    # "Lung small cell carcinoma" are the same disease.
    if "sclc" in s or ("small cell" in s and "lung" in s):
        return "SCLC"
    if "cervical" in s:
        return "CERVICAL"
    if "thyroid" in s:
        return "THYROID"
    if "esophageal" in s or "oesophageal" in s or "esophagus" in s:
        return "ESOPHAGEAL"
    return None


def _apply_cancer_context_override(
    level_map: dict[str, str],
    gene: str,
    alteration: str,
    cancer_type: Optional[str],
) -> dict[str, str]:
    """Apply tumour-context override rules to a drug→level map."""
    context = _normalise_cancer_context(cancer_type)
    if not context:
        return level_map

    gene_upper = _normalise_gene(gene)
    alt_norm = _normalise_alteration(alteration).upper()
    rule = _CANCER_CONTEXT_OVERRIDES.get((gene_upper, alt_norm, context))
    if not rule:
        return level_map

    mode = str(rule.get("mode", "merge"))
    ctx_drugs = dict(rule.get("drugs", {}))

    if mode == "replace":
        # Keep any existing resistance annotations as safety floor.
        replaced = dict(ctx_drugs)
        for drug, level in level_map.items():
            if str(level).upper().startswith("LEVEL_R"):
                replaced[drug] = level
        return replaced

    merged = dict(level_map)
    merged.update(ctx_drugs)
    return merged

# Three-letter amino acid codes to single letter (IUPAC)
_AA3TO1: dict[str, str] = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C",
    "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I",
    "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P",
    "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V",
    "TER": "*", "STOP": "*", "DEL": "del", "INS": "ins", "DUP": "dup",
}


# Explicit static-table gap fill when live API is present but known to be sparse
# for niche variant encodings or tumour-context-specific entries in our curated set.
# Outside these keys, static supplementation in live mode is restricted to R1/R2.
_STATIC_GAP_FILL_KEYS: frozenset[tuple[str, str]] = frozenset(
    {
        ("BRAF", "V600E-CRC"),
        ("EGFR", "EXON20INS"),
        ("ERBB2", "EXON20INS"),
        ("NTRK1", "FUSION"),
        ("ROS1", "FUSION"),
        ("RET", "FUSION"),
        ("FGFR2", "FUSION"),
        ("FGFR2", "AMPLIFICATION"),
    }
)


def _normalise_alteration(alt: str) -> str:
    """Normalise alteration string for lookup: lowercase, strip punctuation,
    convert 3-letter HGVS amino acid codes to 1-letter."""
    # Remove 'p.' HGVS prefix
    s = re.sub(r"^p\.", "", alt, flags=re.IGNORECASE).strip()
    s = s.upper()
    # Convert three-letter amino acid codes: e.g. Thr790Met → T790M
    # Pattern: 3-letter AA code (optional) + number + 3-letter AA code (optional)
    def _replace_aa(m: re.Match) -> str:
        aa = m.group(0)
        return _AA3TO1.get(aa, aa)
    s = re.sub(r"[A-Z]{3}", _replace_aa, s)
    # Strip separators (spaces, dots, hyphens, underscores, colons).
    #
    # The colon matters for fusions. HGVS/ISCN recommend "::" as the fusion
    # delimiter (EML4::ALK), and that is the notation labs are migrating TO,
    # so it is the form that will arrive more often over time, not less.
    # Without stripping it the string never reaches _ALTERATION_ALIASES:
    # EML4-ALK returned 5 drugs while EML4::ALK returned none, likewise for
    # CD74::ROS1, KIF5B::RET, ETV6::NTRK3, PML::RARA and FGFR3::TACC3.
    # Hyphen and double-hyphen (STAR-Fusion writes EML4--ALK) already
    # collapsed to the same key; the colon is simply the case nobody added.
    s = re.sub(r"[.\-_ :]", "", s)
    # Lowercase the final result (test contract: _normalise_alteration returns lowercase)
    s = s.lower()
    return _ALTERATION_ALIASES.get(s, s)


# EGFR exon 19 spans codons ~729-761 (UniProt P00533 domain annotation;
# COSMIC/OncoKB treat any in-frame deletion within this span as a single
# actionable class -- 1st/2nd/3rd-gen EGFR TKIs are effective regardless of
# the exact deletion endpoints). The evidence table only has a handful of
# named endpoint pairs (E746_A750del, etc.) plus a generic EXON19DEL bucket;
# real VCF/cBioPortal data reports dozens of other endpoint combinations
# (e.g. T751_E758del) that are clinically identical but don't match any
# exact key. Real de-identified TCGA data hit this gap directly (see
# docs/REAL_PATIENT_CONCORDANCE_PILOT_2026-07-28.md), which is why this
# exists: exact-alias lookup alone silently drops real, actionable patients.
_EGFR_EXON19_DEL_RANGE = (729, 761)
# KIT exon 11 (juxtamembrane domain, the classic GIST driver hotspot region):
# codons 550-592. Reference: Corless CL et al., Nat Rev Cancer 2011; NCCN GIST
# guidelines. Deliberately scoped to ONLY this one well-documented range --
# not extended to KIT's other exon buckets (9/13/14/17/18) or other genes,
# because getting a domain boundary wrong would silently misclassify a real
# variant into the wrong drug bucket, which is worse than the honest "no
# match" this replaces.
_KIT_EXON11_DEL_RANGE = (550, 592)
# NOTE: _normalise_alteration() strips underscores before this is checked, so
# "T751_E758del" arrives here as "T751E758DEL" -- no separator between the
# two residue tokens. The (?:DEL)? groups aren't ambiguous in practice because
# a lone amino-acid letter can't be immediately followed by another
# letter+digit run except at the second residue boundary.
_RANGE_DEL_RE = re.compile(r"^([A-Z])(\d+)([A-Z])(\d+)DEL(INS[A-Z*]+)?$")

# EGFR/ERBB2 exon 20 span codons ~762-823 (UniProt P00533 / P04626 kinase
# domain annotation). Real exon 20 insertions (a distinct, well-studied class
# from exon 19 deletions -- they confer resistance to classical EGFR TKIs,
# per the EXON20INS table entry's own R1 resistance flags) occur at dozens of
# documented insertion points within this span; the table only has 2-3 named
# examples plus the generic bucket. Same rationale and same conservative,
# gene-specific scoping as the exon 19 / KIT exon 11 fixes above.
_EGFR_EXON20_INS_RANGE = (762, 823)
_ERBB2_EXON20_INS_RANGE = (762, 823)  # ERBB2 (HER2) kinase domain is
# structurally homologous to EGFR's; same codon numbering convention is used
# in the clinical literature for HER2 exon 20 (e.g. A775_G776insYVMA).
# Pure insertion, no deletion: "H773_V774insH" -> normalised "H773V774INSH".
_RANGE_INS_RE = re.compile(r"^([A-Z])(\d+)([A-Z])(\d+)INS[A-Z*]+$")


def _is_range_del_within(alt_norm_upper: str, residue_range: tuple[int, int]) -> bool:
    """True if alt_norm_upper is an in-frame deletion (optionally delins)
    whose residue range falls entirely within the given (lo, hi) span."""
    m = _RANGE_DEL_RE.match(alt_norm_upper)
    if not m:
        return False
    start, end = int(m.group(2)), int(m.group(4))
    lo, hi = residue_range
    return lo <= start <= hi and lo <= end <= hi


def _is_range_ins_within(alt_norm_upper: str, residue_range: tuple[int, int]) -> bool:
    """True if alt_norm_upper is a pure in-frame insertion whose residue
    range falls entirely within the given (lo, hi) span."""
    m = _RANGE_INS_RE.match(alt_norm_upper)
    if not m:
        return False
    start, end = int(m.group(2)), int(m.group(4))
    lo, hi = residue_range
    return lo <= start <= hi and lo <= end <= hi


# In-frame duplication: "A767_V769dup" -> "A767V769DUP", "H773dup" -> "H773DUP".
# Exon 20 insertions are reported both as insertions and as duplications, and a
# tandem duplication of residues is an in-frame insertion at the protein level.
# A767_V769dup is one of the more common EGFR exon 20 insertions and returned
# nothing, because _RANGE_INS_RE requires a literal INS token.
#
# Requiring the DUP token is what keeps this safe. T790M sits inside the same
# codon span but is an EGFR TKI resistance mutation, not an exon 20 insertion,
# and it carries no DUP token so it cannot reach this bucket.
_RANGE_DUP_RE = re.compile(r"^([A-Z])(\d+)(?:([A-Z])(\d+))?DUP$")

# Plain missense: "V559D" -> "V559D".
_RANGE_MISSENSE_RE = re.compile(r"^[A-Z](\d+)[A-Z]$")


def _is_range_dup_within(alt_norm_upper: str, residue_range: tuple[int, int]) -> bool:
    """True if alt_norm_upper is an in-frame duplication, single residue or a
    span, falling entirely within the given (lo, hi) range."""
    m = _RANGE_DUP_RE.match(alt_norm_upper)
    if not m:
        return False
    start = int(m.group(2))
    end = int(m.group(4)) if m.group(4) else start
    lo, hi = residue_range
    return lo <= start <= hi and lo <= end <= hi


def _is_missense_within(alt_norm_upper: str, residue_range: tuple[int, int]) -> bool:
    """True if alt_norm_upper is a single-residue substitution inside the range."""
    m = _RANGE_MISSENSE_RE.match(alt_norm_upper)
    if not m:
        return False
    lo, hi = residue_range
    return lo <= int(m.group(1)) <= hi


def _is_egfr_exon19_range_del(alt_norm_upper: str) -> bool:
    return _is_range_del_within(alt_norm_upper, _EGFR_EXON19_DEL_RANGE)


def _is_kit_exon11_range_del(alt_norm_upper: str) -> bool:
    return _is_range_del_within(alt_norm_upper, _KIT_EXON11_DEL_RANGE)


def _is_kit_exon11_range_missense(alt_norm_upper: str) -> bool:
    """KIT exon 11 point mutations, the imatinib-sensitive GIST genotype.

    Only deletions in this span resolved before, so W557_K558del found evidence
    while V559D found nothing, even though both are exon 11 juxtamembrane
    mutations and both are the classic imatinib-responsive class. That is what
    the EXON11MUT bucket is for.

    Scoped to codons 550-592 exactly as the deletion rule is. KIT's resistance
    mutations live elsewhere: D816V is exon 17 and stays outside this span, so
    it cannot be routed into an imatinib-sensitive bucket by this rule.
    """
    return _is_missense_within(alt_norm_upper, _KIT_EXON11_DEL_RANGE)


def _is_egfr_exon20_range_ins(alt_norm_upper: str) -> bool:
    return (
        _is_range_ins_within(alt_norm_upper, _EGFR_EXON20_INS_RANGE)
        or _is_range_dup_within(alt_norm_upper, _EGFR_EXON20_INS_RANGE)
    )


def _is_erbb2_exon20_range_ins(alt_norm_upper: str) -> bool:
    return (
        _is_range_ins_within(alt_norm_upper, _ERBB2_EXON20_INS_RANGE)
        or _is_range_dup_within(alt_norm_upper, _ERBB2_EXON20_INS_RANGE)
    )


# CALR exon 9 (UniProt P27797) spans roughly codons 359-417; essentially all
# clinically reported MPN-driver CALR mutations are frameshifts starting in
# this span (Type 1: 52bp del, canonical L367fs*46; Type 2: 5bp ins,
# canonical K385fs*47; plus dozens of less common indels reported the same
# way). The table has only the Type 2-named entry plus a generic EXON9DEL
# bucket -- real variants are reported as HGVS frameshift notation
# (L367fs*46, K385Nfs*47, ...), which never matches either literal key.
# Scoped to CALR only and to the documented exon 9 span, same conservative
# rationale as the EGFR/KIT/ERBB2 range fixes above.
_CALR_EXON9_FS_RANGE = (359, 417)
_FS_RE = re.compile(r"^([A-Z])(\d+)[A-Z]?FS\*?\d*$")


def _is_calr_exon9_range_fs(alt_norm_upper: str) -> bool:
    m = _FS_RE.match(alt_norm_upper)
    if not m:
        return False
    pos = int(m.group(2))
    lo, hi = _CALR_EXON9_FS_RANGE
    return lo <= pos <= hi


# Truncating-variant detector for tumour-suppressor loss-of-function evidence.
#
# Tumour suppressors are inactivated by frameshift, nonsense and splice
# variants, and the table curates that evidence under bucket keys like
# ("VHL", "TRUNCATING") or ("RB1", "LOSSOFFUNCTION"). Those buckets were only
# reachable by an exact literal key, so a variant written the way a real
# clinical report writes it returned nothing at all.
#
# A reachability audit over the whole table found this affecting 24 genes --
# every gene carrying loss-of-function evidence. Concrete cases: VHL W117fs
# returned nothing despite ("VHL","TRUNCATING") holding belzutifan; NF1
# truncating variants returned nothing despite selumetinib being FDA-approved
# for NF1; ATM/PALB2/RAD51C/RAD51D/BRIP1/NBN all returned nothing despite
# holding PARP-inhibitor evidence.
#
# Two deliberate limits keep this conservative:
#
#   1. Missense is NOT matched. Whether a given missense change is inactivating
#      cannot be read off the notation -- that is what the AlphaMissense
#      gene-level fallback exists for.
#   2. It only fires for genes that already carry a curated LOF bucket. A
#      truncating variant in an oncogene (EGFR, KRAS, BRAF) finds no bucket and
#      is unaffected, so this cannot invent activating-drug evidence.
_NONSENSE_RE = re.compile(r"^[A-Z]\d+(\*|X)$")
_SPLICE_RE = re.compile(r"^(X\d+_SPLICE|\d+(\+|-)\d+[ACGT]>[ACGT]|IVS\d+.*)$")

# Bucket names that mean "this gene has lost function", in preference order.
# DELETION is deliberately excluded: it denotes a copy-number event (whole-gene
# loss), which is not the same finding as a truncating point variant. Every
# gene in the audit that uses DELETION also carries LOSS or TRUNCATING, so
# excluding it loses no coverage while keeping the semantics honest.
_LOF_BUCKET_PREFERENCE = ("TRUNCATING", "LOSSOFFUNCTION", "INACTIVATING",
                          "PATHOGENIC", "LOSS")


def _is_truncating_variant(alt_norm_upper: str) -> bool:
    if _FS_RE.match(alt_norm_upper):        # frameshift, e.g. W117FS / S1982FS
        return True
    if _NONSENSE_RE.match(alt_norm_upper):  # nonsense, e.g. R161* / K3326X
        return True
    if _SPLICE_RE.match(alt_norm_upper):    # splice, e.g. IVS7+1G>A
        return True
    return "SPLICE" in alt_norm_upper or "TRUNCAT" in alt_norm_upper


def _lof_bucket_for_gene(gene_upper: str) -> Optional[str]:
    """The curated LOF bucket for this gene, or None if it has none.

    Returning None is the guard that keeps oncogenes out: no bucket, no route.
    """
    for key in _LOF_BUCKET_PREFERENCE:
        if (gene_upper, key) in _LEVEL_TABLE:
            return key
    return None


# MET exon 14 skipping.
#
# ("MET","EXON14SKIP") already carries LEVEL_1 capmatinib and tepotinib, both
# FDA-approved specifically for MET exon-14-skipping NSCLC (roughly 3-4% of
# cases). The bucket was reachable only by that literal key, so a real report
# reading "MET X1010_splice" returned nothing.
#
# Exon 14 encodes the juxtamembrane region around residues 963-1010. A splice
# variant at either boundary of that exon is what causes the exon to be
# skipped -- that is the definition of the alteration, so routing splice
# notation in this window to the bucket is mechanical, not a clinical guess.
#
# Deliberately NOT included: D1010 and Y1003 missense substitutions. Several of
# those are documented drivers of exon-14 skipping, but deciding which missense
# changes disrupt splicing is a curation question needing real evidence per
# variant, not something to infer from a residue number. They should be added
# as explicit curated entries if wanted.
_MET_EXON14_RANGE = (963, 1010)


# NOT handled here: bare D1010H/N/Y missense. Those substitutions sit at the
# exon 14 splice donor and are reported in the literature as causing exon 14
# skipping, so routing them to EXON14SKIP is tempting and would make three more
# real variants reachable. It is deliberately not done, because whether a given
# missense change disrupts splicing is a per-variant curation question and this
# module does not author curation. It belongs in the evidence table as explicit
# entries, sourced, not inferred by a matching rule. See the negative test in
# test_oncokb_evidence.py.
def _is_met_exon14_splice(alt_norm_upper: str) -> bool:
    if "SPLICE" not in alt_norm_upper:
        return False
    m = re.search(r"(\d+)", alt_norm_upper)
    if not m:
        return False
    lo, hi = _MET_EXON14_RANGE
    return lo <= int(m.group(1)) <= hi


# Trade name to INN, so a record naming a drug the way it was prescribed
# matches evidence keyed on the generic name.
#
# WHY: nothing mapped trade names, so lookup_oncokb_level("ERBB2",
# "Amplification", "Herceptin") returned None while the same call with
# "trastuzumab" returned LEVEL_1. A sweep of 20 common oncology trade names
# found all 20 unreachable (scripts/audit_drug_names.py).
#
# This matters twice over. Clinical records and prescriptions carry trade
# names, and so do TCGA's treatment fields, which is what the concordance
# benchmark scores our recommendations against. An unmapped trade name there
# scores a miss on a case we actually got right, understating accuracy rather
# than overstating it.
#
# FDA-approved trade names are a naming fact, not a clinical claim, which is
# what makes this safe to write here. Keys are stored already normalised:
# lowercase with whitespace, hyphens and dots removed.
_DRUG_BRAND_ALIASES: dict[str, str] = {
    # EGFR
    "tagrisso": "osimertinib",
    "iressa": "gefitinib",
    "tarceva": "erlotinib",
    "gilotrif": "afatinib", "giotrif": "afatinib",
    "vizimpro": "dacomitinib",
    "rybrevant": "amivantamab",
    "exkivity": "mobocertinib",
    # HER2
    "herceptin": "trastuzumab",
    "enhertu": "trastuzumab deruxtecan",
    "kadcyla": "ado-trastuzumab emtansine",
    "perjeta": "pertuzumab",
    "tykerb": "lapatinib", "tyverb": "lapatinib",
    "nerlynx": "neratinib",
    "tukysa": "tucatinib",
    # BRAF and MEK
    "zelboraf": "vemurafenib",
    "tafinlar": "dabrafenib",
    "mekinist": "trametinib",
    "braftovi": "encorafenib",
    "mektovi": "binimetinib",
    "cotellic": "cobimetinib",
    # ALK and ROS1
    "xalkori": "crizotinib",
    "alecensa": "alectinib",
    "zykadia": "ceritinib",
    "alunbrig": "brigatinib",
    "lorbrena": "lorlatinib",
    "rozlytrek": "entrectinib",
    "augtyro": "repotrectinib",
    # RET, NTRK, MET
    "retevmo": "selpercatinib", "gavreto": "pralsetinib",
    "vitrakvi": "larotrectinib",
    "tabrecta": "capmatinib", "tepmetko": "tepotinib",
    # KRAS
    "lumakras": "sotorasib", "lumykras": "sotorasib",
    "krazati": "adagrasib",
    # PARP
    "lynparza": "olaparib",
    "zejula": "niraparib",
    "talzenna": "talazoparib",
    "rubraca": "rucaparib",
    # PI3K/AKT/mTOR
    "piqray": "alpelisib",
    "truqap": "capivasertib",
    "afinitor": "everolimus",
    # Multikinase and BCR-ABL
    "gleevec": "imatinib", "glivec": "imatinib",
    "sprycel": "dasatinib",
    "tasigna": "nilotinib",
    "iclusig": "ponatinib",
    "sutent": "sunitinib",
    "nexavar": "sorafenib",
    "stivarga": "regorafenib",
    "votrient": "pazopanib",
    "qinlock": "ripretinib",
    "ayvakit": "avapritinib",
    # FLT3 and IDH
    "rydapt": "midostaurin",
    "xospata": "gilteritinib",
    "vanflyta": "quizartinib",
    "tibsovo": "ivosidenib",
    "idhifa": "enasidenib",
    # CDK4/6
    "ibrance": "palbociclib",
    "kisqali": "ribociclib",
    "verzenio": "abemaciclib", "verzenios": "abemaciclib",
    # Immunotherapy
    "keytruda": "pembrolizumab",
    "opdivo": "nivolumab",
    "tecentriq": "atezolizumab",
    "imfinzi": "durvalumab",
    "bavencio": "avelumab",
    "yervoy": "ipilimumab",
    "libtayo": "cemiplimab",
    "jemperli": "dostarlimab",
    # Antiangiogenics and endocrine
    "avastin": "bevacizumab",
    "cyramza": "ramucirumab",
    "lenvima": "lenvatinib",
    "cabometyx": "cabozantinib", "cometriq": "cabozantinib",
    "nolvadex": "tamoxifen",
    "faslodex": "fulvestrant",
    "arimidex": "anastrozole",
    "femara": "letrozole",
    "aromasin": "exemestane",
    "xtandi": "enzalutamide",
    "zytiga": "abiraterone",
    "erleada": "apalutamide",
    "nubeqa": "darolutamide",
    # Other targeted
    "welireg": "belzutifan",
    "balversa": "erdafitinib",
    "pemazyre": "pemigatinib",
    "truseltiq": "infigratinib",
    "revuforj": "revumenib",
    "elrexfio": "elranatamab",
    "imbruvica": "ibrutinib",
    "calquence": "acalabrutinib",
    "brukinsa": "zanubrutinib",
    "venclexta": "venetoclax", "venclyxto": "venetoclax",
    "erivedge": "vismodegib",
    "odomzo": "sonidegib",
    "mektavi": "binimetinib",
}

_table_drugs_cache: tuple[int, frozenset[str]] = (-1, frozenset())


def _known_table_drugs() -> frozenset[str]:
    """Normalised drug names the evidence table actually carries."""
    global _table_drugs_cache
    size = len(_LEVEL_TABLE)
    if _table_drugs_cache[0] != size:
        names: set[str] = set()
        for drugs in _LEVEL_TABLE.values():
            for drug in drugs:
                names.add(re.sub(r"[\s\-.]", "", str(drug).lower()))
        _table_drugs_cache = (size, frozenset(names))
    return _table_drugs_cache[1]


def _normalise_drug(name: str) -> str:
    """Normalise a drug name for matching, resolving trade names to the INN.

    A name the table already carries is returned before any alias is applied,
    so a trade name can never shadow a real generic. This is the same guard
    the gene normaliser uses, added after an unconditional rewrite there
    silently broke H3-3A.
    """
    key = re.sub(r"[\s\-.]", "", (name or "").lower())
    if key in _known_table_drugs():
        return key
    alias = _DRUG_BRAND_ALIASES.get(key)
    if alias:
        return re.sub(r"[\s\-.]", "", alias.lower())
    return key


def lookup_oncokb_level(gene: str, alteration: str, drug_name: str) -> Optional[str]:
    """Return OncoKB evidence level for a gene/alteration/drug triple.

    Returns None if no entry exists (neither sensitive nor resistant).
    Returns LEVEL_R1/LEVEL_R2 if the drug is a known resistance marker.
    """
    gene_upper = _normalise_gene(gene)
    alt_norm = _normalise_alteration(alteration).upper()
    drug_norm = _normalise_drug(drug_name)

    entry = _LEVEL_TABLE.get((gene_upper, alt_norm))
    if entry is None:
        # Try partial key variants
        for (g, a), drugs in _LEVEL_TABLE.items():
            if g == gene_upper and (alt_norm in a or a in alt_norm):
                entry = drugs
                break

    if entry is None:
        return None

    # Match drug name
    for table_drug, level in entry.items():
        if _normalise_drug(table_drug) in drug_norm or drug_norm in _normalise_drug(table_drug):
            return level

    return None


_GENE_FALLBACK_ALTS: tuple[str, ...] = ("ONCOGENICMUTATIONS", "MUTATION", "ONCOGENIC")
_GENE_FALLBACK_AM_THRESHOLD = 0.564


def _has_l1_or_l2_actionable_entry(gene_upper: str) -> bool:
    for (g, _alt), drugs in _LEVEL_TABLE.items():
        if g != gene_upper or not drugs:
            continue
        for level in drugs.values():
            level_upper = _normalise_level_token(str(level) or "")
            if level_upper in {"LEVEL_1", "LEVEL_2"}:
                return True
    return False


def get_known_actionable_gene_count() -> int:
    genes: set[str] = set()
    for (gene, _alt), drugs in _LEVEL_TABLE.items():
        if not drugs:
            continue
        for level in drugs.values():
            level_upper = _normalise_level_token(str(level) or "")
            if level_upper in {"LEVEL_1", "LEVEL_2"}:
                genes.add(gene)
                break
    return len(genes)


def _coerce_float(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cap_fallback_level(level: str) -> str:
    normalized = _normalise_level_token(level) or ""
    if normalized in {"LEVEL_R1", "LEVEL_R2"}:
        return normalized
    return "LEVEL_2B"


def _get_all_drugs_for_variant_internal(
    gene: str,
    alteration: str,
    alphamissense_score: Optional[float] = None,
) -> tuple[dict[str, str], set[str]]:
    """Return all drug→level mappings and fallback provenance for a variant."""
    gene_upper = _normalise_gene(gene)
    alt_norm = _normalise_alteration(alteration).upper()

    # A variant with no name is not a variant with no evidence: it is a
    # question that was never asked. The substring fallback below treats the
    # empty string as a substring of every stored key, so a blank alteration
    # used to come back with whichever entry for this gene happened to be
    # stored first, and an EGFR exon 20 insertion was answered with the drugs
    # for an exon 19 deletion. Refuse the lookup instead.
    if not alt_norm:
        logger.warning(
            "[OncoKB] blank alteration for %s; returning no drugs rather than "
            "the gene's first stored entry", gene_upper,
        )
        return {}, set()

    # ── Compound variant handling (e.g. "T790M+C797S") ────────────────────
    if "+" in alt_norm:
        parts = [p.strip() for p in alt_norm.split("+") if p.strip()]
        merged: dict[str, str] = {}
        for part in parts:
            part_result = _LEVEL_TABLE.get((gene_upper, part), {})
            if not part_result:
                for (g, a), drugs in _LEVEL_TABLE.items():
                    if g == gene_upper and (part in a or a in part) and "+" not in a:
                        part_result = drugs
                        break
            for drug, level in part_result.items():
                if drug not in merged or "R" not in merged[drug]:
                    merged[drug] = level
        part_frozenset = frozenset(parts)
        compound_key = (gene_upper, part_frozenset)
        if compound_key in _COMPOUND_RESISTANCE_TABLE:
            for drug, res_level in _COMPOUND_RESISTANCE_TABLE[compound_key].items():
                merged[drug] = res_level
        return merged, set()

    # ── Standard single-variant lookup ────────────────────────────────────
    result = _LEVEL_TABLE.get((gene_upper, alt_norm), {})
    if not result:
        for (g, a), drugs in _LEVEL_TABLE.items():
            if g == gene_upper and "+" not in a and (alt_norm in a or a in alt_norm):
                result = drugs
                break
    if not result and gene_upper == "EGFR" and _is_egfr_exon19_range_del(alt_norm):
        result = _LEVEL_TABLE.get(("EGFR", "EXON19DEL"), {})
    if not result and gene_upper == "KIT" and _is_kit_exon11_range_del(alt_norm):
        result = _LEVEL_TABLE.get(("KIT", "EXON11DEL"), {})
    if not result and gene_upper == "KIT" and _is_kit_exon11_range_missense(alt_norm):
        result = _LEVEL_TABLE.get(("KIT", "EXON11MUT"), {})
    if not result and gene_upper == "EGFR" and _is_egfr_exon20_range_ins(alt_norm):
        result = _LEVEL_TABLE.get(("EGFR", "EXON20INS"), {})
    if not result and gene_upper == "ERBB2" and _is_erbb2_exon20_range_ins(alt_norm):
        result = _LEVEL_TABLE.get(("ERBB2", "EXON20INS"), {})
    if not result and gene_upper == "CALR" and _is_calr_exon9_range_fs(alt_norm):
        result = _LEVEL_TABLE.get(("CALR", "EXON9DEL"), {})
    if not result and gene_upper == "MET" and _is_met_exon14_splice(alt_norm):
        result = _LEVEL_TABLE.get(("MET", "EXON14SKIP"), {})
    if not result and _is_truncating_variant(alt_norm):
        _lof_key = _lof_bucket_for_gene(gene_upper)
        if _lof_key:
            result = _LEVEL_TABLE.get((gene_upper, _lof_key), {})
    if result:
        return dict(result), set()

    # Gene-level fallback for non-hotspot activating variants.
    am_score = _coerce_float(alphamissense_score)
    if am_score is None or am_score < _GENE_FALLBACK_AM_THRESHOLD:
        return {}, set()
    if not _has_l1_or_l2_actionable_entry(gene_upper):
        return {}, set()

    for fallback_alt in _GENE_FALLBACK_ALTS:
        fallback = _LEVEL_TABLE.get((gene_upper, fallback_alt))
        if fallback:
            capped = {drug: _cap_fallback_level(level) for drug, level in fallback.items()}
            return capped, set(capped.keys())

    return {}, set()


def get_all_drugs_for_variant(
    gene: str,
    alteration: str,
    alphamissense_score: Optional[float] = None,
) -> dict[str, str]:
    levels, _fallback_drugs = _get_all_drugs_for_variant_internal(
        gene,
        alteration,
        alphamissense_score=alphamissense_score,
    )
    return levels


def get_all_drugs_for_variant_with_metadata(
    gene: str,
    alteration: str,
    alphamissense_score: Optional[float] = None,
) -> dict[str, object]:
    levels, fallback_drugs = _get_all_drugs_for_variant_internal(
        gene,
        alteration,
        alphamissense_score=alphamissense_score,
    )
    return {
        "drug_levels": levels,
        "gene_fallback_drugs": sorted(fallback_drugs),
        "known_actionable_gene": _has_l1_or_l2_actionable_entry(_normalise_gene(gene)),
        "alphamissense_score": _coerce_float(alphamissense_score),
    }


def get_all_drugs_for_variant_live(
    gene: str,
    alteration: str,
    cancer_type: Optional[str] = None,
    alphamissense_score: Optional[float] = None,
) -> dict[str, str]:
    """Synchronous live-API-first wrapper for get_all_drugs_for_variant.

    Priority order:
      1. Live OncoKB API (when ONCOKB_API_TOKEN is set in env/config).
         Covers all OncoKB levels across >5,000 variant/cancer combinations.
      2. Curated static table (always merged for resistance entries).

    The static table is ALWAYS consulted for resistance (LEVEL_R1/R2) entries
    regardless of whether the live API returned data, because resistance
    annotations are safety-critical and the live API may not always flag them.

    Use this function in benchmarks, demo scripts, and any offline analysis
    that should reflect live-API performance when a token is available.
    """
    if not _normalise_alteration(alteration):
        return {}

    token = _get_oncokb_token()

    def _merge_live_with_static_safety(live: dict[str, str]) -> dict[str, str]:
        """Merge policy for live mode: resistance always, static gap fill by allowlist."""
        gene_upper = _normalise_gene(gene)
        alt_norm = _normalise_alteration(alteration)
        allow_gap_fill = (gene_upper, alt_norm) in _STATIC_GAP_FILL_KEYS

        merged = dict(live)
        static = get_all_drugs_for_variant(
            gene,
            alteration,
            alphamissense_score=alphamissense_score,
        )
        for drug, level in static.items():
            level_upper = str(level).upper()
            is_resistance = level_upper.startswith("LEVEL_R")
            if is_resistance:
                merged[drug] = level
            elif allow_gap_fill and drug not in merged:
                merged[drug] = level
        return _apply_cancer_context_override(merged, gene, alteration, cancer_type)

    if not token:
        # No live API — return curated table only
        static_only = get_all_drugs_for_variant(
            gene,
            alteration,
            alphamissense_score=alphamissense_score,
        )
        return _apply_cancer_context_override(static_only, gene, alteration, cancer_type)

    try:
        import asyncio

        async def _fetch() -> dict[str, str]:
            from services.oncokb import OncoKBClient
            client = OncoKBClient(token)
            annotation = await client.annotate_mutation(gene, alteration, cancer_type)
            treatments = annotation.get("treatments", [])
            live: dict[str, str] = {}
            for t in treatments:
                level = t.get("level", "")
                for drug in t.get("drugs", []):
                    name_raw = drug.get("drugName", "")
                    if name_raw:
                        live[name_raw.lower()] = level
            return live

        # Run async fetch in a new event loop (sync context)
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                raise RuntimeError("closed")
            live_drugs = loop.run_until_complete(_fetch())
        except RuntimeError:
            live_drugs = asyncio.run(_fetch())

    except Exception as exc:
        logger.warning(
            "[OncoKB API] Live lookup failed for %s %s — applying safety-only static merge: %s",
            gene, alteration, exc,
        )
        return _merge_live_with_static_safety({})

    if not live_drugs:
        logger.info(
            "[OncoKB API] No treatments from API for %s %s; applying safety-only static merge",
            gene,
            alteration,
        )
        return _merge_live_with_static_safety({})

    merged = _merge_live_with_static_safety(live_drugs)

    logger.info(
        "[OncoKB API] Live hit for %s %s: %d drugs (merged with static safety/gap rules)",
        gene,
        alteration,
        len(live_drugs),
    )
    return merged


def get_all_drugs_for_variant_live_with_metadata(
    gene: str,
    alteration: str,
    cancer_type: Optional[str] = None,
    alphamissense_score: Optional[float] = None,
) -> dict[str, object]:
    token = _get_oncokb_token()

    def _merge_live_with_static_safety_and_meta(live: dict[str, str]) -> tuple[dict[str, str], set[str]]:
        gene_upper = _normalise_gene(gene)
        alt_norm = _normalise_alteration(alteration)
        allow_gap_fill = (gene_upper, alt_norm) in _STATIC_GAP_FILL_KEYS

        merged = dict(live)
        fallback_drugs: set[str] = set()
        static_meta = get_all_drugs_for_variant_with_metadata(
            gene,
            alteration,
            alphamissense_score=alphamissense_score,
        )
        static = dict(static_meta.get("drug_levels") or {})
        static_fallback = set(static_meta.get("gene_fallback_drugs") or [])
        for drug, level in static.items():
            level_upper = str(level).upper()
            is_resistance = level_upper.startswith("LEVEL_R")
            if is_resistance:
                merged[drug] = level
            elif allow_gap_fill and drug not in merged:
                merged[drug] = level

            if drug in static_fallback and drug in merged:
                fallback_drugs.add(drug)

        adjusted = _apply_cancer_context_override(merged, gene, alteration, cancer_type)
        return adjusted, {d for d in fallback_drugs if d in adjusted}

    if not token:
        static_meta = get_all_drugs_for_variant_with_metadata(
            gene,
            alteration,
            alphamissense_score=alphamissense_score,
        )
        levels = _apply_cancer_context_override(
            dict(static_meta.get("drug_levels") or {}),
            gene,
            alteration,
            cancer_type,
        )
        fallback = [d for d in static_meta.get("gene_fallback_drugs") or [] if d in levels]
        return {
            "drug_levels": levels,
            "gene_fallback_drugs": sorted(fallback),
            "known_actionable_gene": bool(static_meta.get("known_actionable_gene")),
            "alphamissense_score": static_meta.get("alphamissense_score"),
            # No token configured: this answer came from the table, whatever the
            # table currently is. F4 — the caller has to be able to say so.
            "evidence_provenance": get_evidence_provenance(),
        }

    try:
        import asyncio

        async def _fetch() -> dict[str, str]:
            from services.oncokb import OncoKBClient
            client = OncoKBClient(token)
            annotation = await client.annotate_mutation(gene, alteration, cancer_type)
            treatments = annotation.get("treatments", [])
            live: dict[str, str] = {}
            for t in treatments:
                level = t.get("level", "")
                for drug in t.get("drugs", []):
                    name_raw = drug.get("drugName", "")
                    if name_raw:
                        live[name_raw.lower()] = level
            return live

        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                raise RuntimeError("closed")
            live_drugs = loop.run_until_complete(_fetch())
        except RuntimeError:
            live_drugs = asyncio.run(_fetch())

    except Exception as exc:
        logger.warning(
            "[OncoKB API] Live lookup failed for %s %s — applying safety-only static merge: %s",
            gene, alteration, exc,
        )
        merged_levels, fallback_drugs = _merge_live_with_static_safety_and_meta({})
        return {
            "drug_levels": merged_levels,
            "gene_fallback_drugs": sorted(fallback_drugs),
            "known_actionable_gene": _has_l1_or_l2_actionable_entry(_normalise_gene(gene)),
            "alphamissense_score": _coerce_float(alphamissense_score),
            # The live lookup failed. This is F3 territory as well as F4: the
            # answer is the table's, and the caller must not read it as current.
            "evidence_provenance": get_evidence_provenance(),
        }

    merged_levels, fallback_drugs = _merge_live_with_static_safety_and_meta(live_drugs)
    return {
        "drug_levels": merged_levels,
        "gene_fallback_drugs": sorted(fallback_drugs),
        "known_actionable_gene": _has_l1_or_l2_actionable_entry(_normalise_gene(gene)),
        "alphamissense_score": _coerce_float(alphamissense_score),
        "evidence_provenance": _live_api_provenance(),
    }


# ── Compound resistance handling ──────────────────────────────────────────────

# Compound-resistance table: when a patient has BOTH alteration_A and alteration_B
# in the SAME gene (or a defined compound context), additional resistance annotations
# are applied on top of the single-variant table.
#
# Key: (GENE, FROZENSET of normalised alterations that must BOTH be present)
# Value: {drug_name_lower: resistance_level}
#
# Sources:
#   - EGFR T790M + C797S: Thress et al. Nat Med 2015 (osimertinib resistance)
#   - ABL1 T315I + E255K: Zabriskie et al. Cancer Cell 2014 (ponatinib resistance)
#   - ALK L1196M: Shaw et al. NEJM 2014 (crizotinib resistance, 3rd-gen susceptible)

_COMPOUND_RESISTANCE_TABLE: dict[tuple[str, frozenset], dict[str, str]] = {
    # EGFR T790M acquired, then C797S acquired on top → Osimertinib becomes resistant
    ("EGFR", frozenset({"T790M", "C797S"})): {
        "osimertinib": "LEVEL_R1",
        "erlotinib": "LEVEL_R1",
        "gefitinib": "LEVEL_R1",
        "afatinib": "LEVEL_R1",
    },
    # EGFR T790M + L718V/Q compound → Osimertinib resistant (Fassunke et al. 2018)
    ("EGFR", frozenset({"T790M", "L718V"})): {
        "osimertinib": "LEVEL_R1",
    },
    ("EGFR", frozenset({"T790M", "L718Q"})): {
        "osimertinib": "LEVEL_R1",
    },
    # ABL1 T315I compound resistance against ponatinib (rare)
    ("ABL1", frozenset({"T315I", "E255K"})): {
        "ponatinib": "LEVEL_R2",
        "imatinib": "LEVEL_R1",
        "dasatinib": "LEVEL_R1",
        "nilotinib": "LEVEL_R1",
        "bosutinib": "LEVEL_R1",
    },
    ("ABL1", frozenset({"T315I", "F317L"})): {
        "ponatinib": "LEVEL_R2",
    },
}


def annotate_compound_resistance(
    candidates: list[dict],
    gene: str,
    alterations: list[str],
) -> list[dict]:
    """Apply compound-resistance rules when multiple alterations are present.

    Unlike single-variant annotation, compound resistance requires BOTH
    alterations to be present simultaneously (e.g., T790M + C797S → Osimertinib R1).

    This should be called AFTER annotate_candidates() with the full list of
    alterations detected for the same gene.

    Args:
        candidates:   List of candidate dicts (already single-variant annotated).
        gene:         Gene symbol (e.g. "EGFR").
        alterations:  All normalised alterations present for this gene
                      (e.g. ["T790M", "C797S"]).

    Returns:
        Same list with compound resistance levels overlaid where applicable.
    """
    if len(alterations) < 2:
        return candidates  # Compound resistance requires ≥ 2 alterations

    gene_upper = _normalise_gene(gene)
    alt_norms = frozenset(_normalise_alteration(a).upper() for a in alterations)

    compound_drugs: dict[str, str] = {}
    for (tbl_gene, tbl_alts), drugs in _COMPOUND_RESISTANCE_TABLE.items():
        if tbl_gene == gene_upper and tbl_alts.issubset(alt_norms):
            compound_drugs.update(drugs)

    if not compound_drugs:
        return candidates

    for cand in candidates:
        drug_name = cand.get("drug_name") or cand.get("preferred_name") or ""
        drug_norm = _normalise_drug(drug_name)
        for r_drug, r_level in compound_drugs.items():
            if _normalise_drug(r_drug) in drug_norm or drug_norm in _normalise_drug(r_drug):
                existing = cand.get("oncokb_level", "")
                # Apply compound resistance — overrides previous sensitivity annotation
                if not existing or "R" not in existing:
                    cand["oncokb_level"] = r_level
                    cand["_compound_resistance"] = True
                break

    # Inject compound-resistant annotations for drugs not yet in the list
    existing_norms = {_normalise_drug(c.get("drug_name") or "") for c in candidates}
    for r_drug, r_level in compound_drugs.items():
        rn = _normalise_drug(r_drug)
        already_present = any(rn in e or e in rn for e in existing_norms)
        if not already_present:
            candidates.append({
                "drug_name": r_drug.title(),
                "is_approved": False,
                "max_phase": None,
                "opentargets_score": None,
                "oncokb_level": r_level,
                "chembl_id": None,
                "binding_score": None,
                "_compound_resistance": True,
                "_injected_from_compound_table": True,
            })
            existing_norms.add(rn)

    logger.info(
        "[OncoKB] Compound resistance applied for %s with alterations %s — "
        "%d drug(s) affected",
        gene, alterations, len(compound_drugs),
    )
    return candidates


def annotate_candidates(
    candidates: list[dict],
    gene: str,
    alteration: str,
    inject_missing_level1: bool = True,
) -> list[dict]:
    """Set oncokb_level on each candidate based on the lookup table.

    Overwrites any existing oncokb_level only if the table has an entry.
    Preserves None (not in table) vs. actual level assignments.

    When inject_missing_level1=True (default), any LEVEL_1 drug from the
    curated table that is absent from the candidate list is appended with
    baseline opentargets_score=0.85. This prevents a drug like Osimertinib
    from being invisible simply because OpenTargets returned it outside the
    query page limit.
    """
    # If called with empty candidates, nothing to annotate or inject into
    if not candidates:
        return candidates

    # Get all drug→level for this variant up front
    variant_drugs = get_all_drugs_for_variant(gene, alteration)
    if not variant_drugs:
        logger.debug("No OncoKB table entries for %s %s", gene, alteration)
        return candidates

    n_annotated = 0
    for cand in candidates:
        drug_name = cand.get("drug_name") or cand.get("preferred_name") or ""
        level = lookup_oncokb_level(gene, alteration, drug_name)
        if level is not None:
            cand["oncokb_level"] = level
            n_annotated += 1

    logger.info(
        "[OncoKB] Annotated %d/%d candidates for %s %s",
        n_annotated, len(candidates), gene, alteration,
    )

    if inject_missing_level1:
        existing_norms = {_normalise_drug(c.get("drug_name") or "") for c in candidates}
        n_injected = 0
        for table_drug, level in variant_drugs.items():
            if level not in ("LEVEL_1", "LEVEL_2"):
                continue
            tn = _normalise_drug(table_drug)
            # Check if this drug (or a close variant) is already present
            already_present = any(tn in e or e in tn for e in existing_norms)
            if not already_present:
                candidates.append({
                    "drug_name": table_drug.title(),  # e.g. "Osimertinib"
                    "is_approved": level == "LEVEL_1",
                    "max_phase": "APPROVAL" if level == "LEVEL_1" else "PHASE3",
                    # opentargets_score is None because we have no actual OT query
                    # result for this drug — it was absent from the OT response.
                    # Setting it to a fake value would inflate the rank_score via
                    # weight redistribution. The oncokb_level carries the evidence.
                    "opentargets_score": None,
                    "oncokb_level": level,
                    "chembl_id": None,
                    "binding_score": None,
                    "_injected_from_oncokb_table": True,
                })
                existing_norms.add(tn)
                n_injected += 1

        if n_injected:
            logger.info(
                "[OncoKB] Injected %d missing Level 1/2 drugs for %s %s",
                n_injected, gene, alteration,
            )

    return candidates


def _get_oncokb_token() -> str:
    """Retrieve ONCOKB_API_TOKEN from environment or app settings."""
    try:
        import os
        token = os.environ.get("ONCOKB_API_TOKEN", "")
        if not token:
            from config import settings
            token = getattr(settings, "oncokb_api_token", "") or ""
        return token
    except Exception:
        return ""


def _merge_resistance_from_table(
    candidates: list[dict], gene: str, alteration: str
) -> list[dict]:
    """Overlay LEVEL_R1/R2 resistance entries from the static table.

    Resistance labels are safety-critical. Even when the live API is the
    primary annotation source, known resistance designations from the curated
    table (e.g. Afatinib LEVEL_R1 for EGFR T790M) must be preserved.
    Only downgrades existing annotations; never upgrades via this path.
    """
    variant_drugs = get_all_drugs_for_variant(gene, alteration)
    resistance_drugs = {k: v for k, v in variant_drugs.items() if "R" in v}
    if not resistance_drugs:
        return candidates

    for cand in candidates:
        drug_name = cand.get("drug_name") or cand.get("preferred_name") or ""
        drug_norm = _normalise_drug(drug_name)
        for r_drug, r_level in resistance_drugs.items():
            if _normalise_drug(r_drug) in drug_norm or drug_norm in _normalise_drug(r_drug):
                existing = cand.get("oncokb_level", "")
                # Apply resistance only if not already flagged as resistant
                if not existing or "R" not in existing:
                    cand["oncokb_level"] = r_level
                break

    return candidates


async def annotate_candidates_with_oncokb(
    candidates: list[dict],
    gene: str,
    protein_change: str,
    cancer_type: Optional[str] = None,
) -> list[dict]:
    """Annotate candidates: live OncoKB API first, curated table as fallback.

    When ONCOKB_API_TOKEN is set the live API is the primary source — it covers
    all OncoKB levels (1–4), novel variants, and tumour-type-specific evidence
    that the static table cannot provide.  Resistance entries from the curated
    table are always merged in afterwards regardless of which path ran, because
    they are safety-critical and must never be silently omitted.

    Fallback order when no token is configured (or API call fails):
        curated table → injected Level 1/2 drugs
    """
    token = _get_oncokb_token()

    if token:
        # ── Primary path: live OncoKB API ──────────────────────────────────
        try:
            from services.oncokb import OncoKBClient
            client = OncoKBClient(token)
            annotation = await client.annotate_mutation(gene, protein_change, cancer_type)
            treatments = annotation.get("treatments", [])

            # Build normalised drug→level map
            live_levels: dict[str, str] = {}
            for t in treatments:
                level = t.get("level", "")
                for drug in t.get("drugs", []):
                    name_raw = drug.get("drugName", "")
                    if name_raw:
                        live_levels[_normalise_drug(name_raw)] = level

            if live_levels:
                # Annotate existing candidates from live data
                n_annotated = 0
                for cand in candidates:
                    drug_name = cand.get("drug_name") or cand.get("preferred_name") or ""
                    drug_norm = _normalise_drug(drug_name)
                    for live_drug, level in live_levels.items():
                        if live_drug in drug_norm or drug_norm in live_drug:
                            cand["oncokb_level"] = level
                            n_annotated += 1
                            break

                # Inject missing Level 1/2 drugs reported by the API
                existing_norms = {_normalise_drug(c.get("drug_name") or "") for c in candidates}
                n_injected = 0
                for t in treatments:
                    level = t.get("level", "")
                    if level not in ("LEVEL_1", "LEVEL_2"):
                        continue
                    for drug in t.get("drugs", []):
                        name_raw = drug.get("drugName", "")
                        if not name_raw:
                            continue
                        dn = _normalise_drug(name_raw)
                        if not any(dn in e or e in dn for e in existing_norms):
                            candidates.append({
                                "drug_name": name_raw,
                                "is_approved": level == "LEVEL_1",
                                "max_phase": "APPROVAL" if level == "LEVEL_1" else "PHASE3",
                                # opentargets_score left None: the OncoKB API confirmed
                                # this drug's level but we have no OpenTargets association
                                # score for it. The oncokb_level is the evidence source.
                                "opentargets_score": None,
                                "oncokb_level": level,
                                "chembl_id": None,
                                "binding_score": None,
                                "_injected_from_oncokb_api": True,
                            })
                            existing_norms.add(dn)
                            n_injected += 1

                logger.info(
                    "[OncoKB API] %s %s — annotated %d, injected %d (live API)",
                    gene, protein_change, n_annotated, n_injected,
                )

                # Always overlay resistance entries from the static table
                candidates = _merge_resistance_from_table(candidates, gene, protein_change)
                return candidates

            logger.info(
                "[OncoKB API] No treatments returned for %s %s; falling back to table",
                gene, protein_change,
            )

        except Exception as exc:
            logger.warning(
                "[OncoKB API] Live lookup failed for %s %s — falling back to curated table: %s",
                gene, protein_change, exc,
            )

    # ── Fallback path: curated static table ────────────────────────────────
    candidates = annotate_candidates(candidates, gene, protein_change)
    return candidates
