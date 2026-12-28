"""
AI Worker — AlphaMissense + OncoKB + COSMIC + cBioPortal + AlphaFold + DiffDock pipeline.

Steps:
  1. Load mutations from DB
  2. Run AlphaMissense to classify each mutation (lookup from pre-computed scores DB)
  3. Query OncoKB for actionability level
  4. COSMIC + cBioPortal enrichment for the top gene (population frequency context)
  5. For targetable mutations:
       a. Derive mutated protein sequence and submit to AlphaFold Server
       b. Resolve Ensembl gene ID via OpenTargets
       c. Fetch associated drugs from OpenTargets GraphQL
       d. Enrich each drug with ChEMBL properties (SMILES, phase, approval)
       e. Score protein-ligand binding with DiffDock using the mutated structure
       f. Compute composite rank_score via ranking.py
  6. Generate plain-language LLM summary for the patient
  7. Store results + repurposing candidates in DB
  8. Queue notify worker
"""
import logging
import asyncio
import sys
from pathlib import Path
from typing import TYPE_CHECKING

# Allow importing from the ai/ package at repo root
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

if TYPE_CHECKING:
    # Runtime imports of the DB models stay inside the task body, so the Celery
    # module can be imported without pulling in SQLAlchemy. Names used only in
    # annotations still have to resolve for a linter, hence both here.
    from models.mutation import EvidenceLookupStatus, OncoKBLevel

from workers import celery_app
from workers._failure import (
    ANALYSIS_FAILURE_REASON,
    is_final_attempt,
    mark_submission_failed,
)

logger = logging.getLogger(__name__)


@celery_app.task(
    name="workers.ai_worker.run_ai_analysis",
    bind=True,
    max_retries=2,
    default_retry_delay=120,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_ai_analysis(
    self,
    submission_id: str,
    patient_id: str,
    vcf_s3_key: str,
    cancer_type: str,
    line_of_therapy: int | None = None,
    treatment_intent: str | None = None,
):
    from workers._db_sync import get_sync_session
    from models.submission import Submission, SubmissionStatus
    from models.mutation import Mutation, MutationClassification, OncoKBLevel
    from models.result import Result
    from models.repurposing import RepurposingCandidate

    logger.info(f"[ai] Starting AI analysis for submission {submission_id}")

    try:
        with get_sync_session() as db:
            from sqlalchemy import select
            mutations = db.execute(
                select(Mutation).where(Mutation.submission_id == submission_id)
            ).scalars().all()

            if not mutations:
                # A clean sample with nothing to rank is a finished analysis,
                # not a stuck one. Left in awaiting_ai, the stale sweeper would
                # later report it to the patient as timed out.
                logger.warning(f"[ai] No mutations found for {submission_id}")
                existing = db.execute(
                    select(Result).where(Result.submission_id == submission_id)
                ).scalar_one_or_none()
                if existing is None:
                    db.add(Result(
                        submission_id=submission_id,
                        has_targetable_mutation=False,
                        summary_text="No somatic mutations were detected in the submitted file.",
                        algorithm_version=_capture_algorithm_version(),
                    ))
                submission = db.get(Submission, submission_id)
                submission.status = SubmissionStatus.complete
                from datetime import datetime, UTC
                submission.completed_at = datetime.now(UTC).replace(tzinfo=None)
                db.commit()
                logger.info(f"[ai] Analysis complete for {submission_id}: no mutations detected")
                _notify_results_ready(submission_id, patient_id)
                return

            # Step 1: AlphaMissense classification
            for mutation in mutations:
                score = _run_alphamissense(mutation.gene, mutation.hgvs_notation)
                if score is not None:
                    mutation.alphamissense_score = score
                    from ai.alphamissense.classify import classifier
                    label = classifier.classify(score)
                    if label == "likely_pathogenic":
                        mutation.classification = MutationClassification.pathogenic
                    elif label == "likely_benign":
                        mutation.classification = MutationClassification.likely_benign
                    else:
                        mutation.classification = MutationClassification.uncertain

            # Step 2: OncoKB actionability
            #
            # A failed lookup is recorded, not swallowed. Without this, an
            # unreachable OncoKB (no token, network error, rate limit) produces
            # a report identical to one where the variant genuinely has no
            # actionable evidence, and a false negative reads as a true
            # negative to whoever opens it.
            targetable_mutations = []
            resistance_by_mutation: dict[int, OncoKBLevel] = {}
            oncokb_lookup_failures: list[str] = []
            for mutation in mutations:
                oncokb_data, lookup_status = _query_oncokb_with_status(
                    mutation.gene, mutation.hgvs_notation, cancer_type
                )
                # Stamped whatever the outcome, so a reader can tell which
                # specific gene was not checked rather than inferring it from a
                # log line (risk_analysis.md F3).
                mutation.evidence_lookup_status = lookup_status
                if not oncokb_data:
                    oncokb_lookup_failures.append(mutation.gene)
                    continue

                mutation.oncokb_level = oncokb_data.get("level", OncoKBLevel.unknown)

                # Kept separately: a variant can carry a sensitive level for one
                # drug and a resistance level for another, and oncokb_level only
                # has room for one of them.
                resistance = oncokb_data.get("resistance_level")
                if resistance in (OncoKBLevel.r1, OncoKBLevel.r2):
                    resistance_by_mutation[id(mutation)] = resistance

                if mutation.oncokb_level in (
                    OncoKBLevel.level_1, OncoKBLevel.level_2, OncoKBLevel.level_3a
                ):
                    mutation.is_targetable = True
                    targetable_mutations.append(mutation)

            if oncokb_lookup_failures:
                logger.warning(
                    "[oncokb] lookup unavailable for %d variant(s): %s; "
                    "absence of actionable evidence is NOT established for these",
                    len(oncokb_lookup_failures),
                    ", ".join(sorted(set(oncokb_lookup_failures))),
                )

            db.commit()

        # Step 3: COSMIC + cBioPortal enrichment for the top mutated gene
        cosmic_sample_count = 0
        cbioportal_data: list[dict] = []

        # Determine top gene from all mutations (not just targetable) for enrichment
        enrich_gene = targetable_mutations[0].gene if targetable_mutations else (
            mutations[0].gene if mutations else None
        )

        if enrich_gene:
            try:
                cosmic_sample_count, cbioportal_data = asyncio.run(_enrich_from_databases(
                    enrich_gene, cancer_type
                ))
            except Exception as enrich_exc:
                logger.warning("[ai] Database enrichment failed for %s: %s", enrich_gene, enrich_exc)

        # Step 4: Drug repurposing for targetable mutations
        repurposing_candidates = []
        target_gene = None
        alphafold_pdb_path: str | None = None
        combination_therapy_data: list[dict] = []
        excluded_candidates: list[dict] = []

        if targetable_mutations:
            top_mutation = targetable_mutations[0]
            target_gene = top_mutation.gene

            # Two different variant strings, for two different purposes.
            # The short substitution form is what AlphaFold's apply_mutation
            # can act on, and it only exists for a single amino acid swap.
            # Every lookup that asks "what is this variant" needs the name the
            # lab reported, which for a deletion, insertion, frameshift,
            # splice change, exon skipping or fusion is the only name there is.
            structure_variant = (
                _hgvs_to_short(top_mutation.hgvs_notation)
                if top_mutation.hgvs_notation
                else None
            )
            top_variant = _evidence_variant_name(top_mutation.hgvs_notation)

            # Aggregate candidate drugs from multiple evidence sources, then
            # score them against the mutation-specific structure when possible.
            drugs, alphafold_pdb_path, excluded_candidates = _query_repurposing_candidates(
                target_gene,
                protein_variant=structure_variant,
                hgvs=top_mutation.hgvs_notation,
                cancer_type=cancer_type,
                submission_id=submission_id,
            )

            drugs = _apply_candidate_pool_policy(
                drugs, target_gene, top_variant, top_mutation.alphamissense_score
            )

            # Indication gate (OO-26). Both tiers hand out a gene's drugs
            # whatever the cancer and whatever the alteration. Drop a drug only
            # on positive evidence that its label does not cover this gene,
            # alteration, cancer or line; keep what it withholds for the report.
            try:
                from services.indication_gate import partition_candidates as _indication_partition

                drugs, not_indicated = _indication_partition(
                    drugs,
                    target_gene,
                    top_variant or "",
                    cancer_type,
                    line_of_therapy=line_of_therapy,
                    intent=treatment_intent,
                )
                excluded_candidates = list(excluded_candidates) + not_indicated
            except Exception as exc:  # noqa: BLE001 - never fail a case on the gate
                logger.warning("[ai] indication gate unavailable (%s); unfiltered", exc)

            # Compound resistance, read from the patient's own variant list.
            # The table saying osimertinib is resistant for EGFR T790M with
            # C797S was only ever reached by a script, so a patient carrying
            # both was offered the drug they are already progressing on. Only
            # variants in the same gene as the candidates count, because that
            # is what the table is keyed on.
            same_gene_alterations = [
                m.hgvs_notation
                for m in mutations
                if m.hgvs_notation and (m.gene or "").upper() == (target_gene or "").upper()
            ]
            drugs, compound_resistant = _partition_compound_resistance(
                drugs, target_gene, same_gene_alterations
            )
            excluded_candidates = list(excluded_candidates) + compound_resistant

            # Score each drug using the composite ranking algorithm
            from ai.ranking import rank_candidates

            for drug in drugs[:25]:  # Process top 25 candidates (expanded from 10)
                drug["alphamissense_score"] = (
                    top_mutation.alphamissense_score if hasattr(top_mutation, "alphamissense_score") else None
                )
                drug["oncokb_level"] = (
                    top_mutation.oncokb_level.value if hasattr(top_mutation, "oncokb_level") else None
                )

            # Resistance must reach the ranker. Comparing against "LEVEL_R1"
            # here never matched, because the enum stores "R1", so this was
            # dead code and rank_candidates was always called with no
            # resistance context. Compare enum to enum instead.
            resistance_context = None
            top_level = getattr(top_mutation, "oncokb_level", None)
            resistance_level = resistance_by_mutation.get(id(top_mutation))
            if top_level in (OncoKBLevel.r1, OncoKBLevel.r2):
                resistance_level = top_level
            if resistance_level in (OncoKBLevel.r1, OncoKBLevel.r2):
                resistance_context = {
                    "gene": target_gene,
                    "variant": top_variant,
                    "level": f"LEVEL_{resistance_level.value}",
                }

            # Step 4b: Immunotherapy biomarkers (TMB, MSI-H, HRD, POLE)
            mutation_dicts = [
                {
                    "gene": m.gene,
                    "mutation_type": getattr(m, "mutation_type", ""),
                    "ref": getattr(m, "ref_allele", ""),
                    "alt": getattr(m, "alt_allele", ""),
                }
                for m in mutations
            ]
            try:
                from services.immunotherapy_biomarkers import (
                    compute_immunotherapy_profile,
                    get_immunotherapy_candidates,
                    immunotherapy_candidates_to_drug_dicts,
                )
                imm_profile = compute_immunotherapy_profile(mutation_dicts)
                imm_candidates = get_immunotherapy_candidates(imm_profile, cancer_type)
                imm_drug_dicts = immunotherapy_candidates_to_drug_dicts(imm_candidates)
                logger.info("[ai] immunotherapy candidates: %d", len(imm_drug_dicts))
            except Exception as _imm_exc:
                logger.warning("[ai] immunotherapy biomarkers failed: %s", _imm_exc)
                imm_drug_dicts = []

            # Step 4c: Mutational signature analysis
            try:
                from services.mutational_signatures import (
                    analyse_signatures_from_mutations,
                    signature_candidates_to_drug_dicts,
                )
                sig_result = analyse_signatures_from_mutations(mutation_dicts)
                sig_drug_dicts = signature_candidates_to_drug_dicts(sig_result)
                logger.info("[ai] signature candidates: %d (sig=%s)", len(sig_drug_dicts), sig_result.dominant_signature)
            except Exception as _sig_exc:
                logger.warning("[ai] mutational signature analysis failed: %s", _sig_exc)
                sig_drug_dicts = []

            # Step 4d: RNA-seq fusion detection (optional — only when output files present)
            fusion_drug_dicts = _get_fusion_candidates(submission_id)

            # Merge all candidate sources; deduplicate by drug name (keep highest oncokb level)
            drugs = _merge_drug_candidates(drugs, imm_drug_dicts + sig_drug_dicts + fusion_drug_dicts)

            ranked = rank_candidates(drugs[:40], resistance_context=resistance_context)

            # Combination therapy scoring against the final merged drug pool
            try:
                from services.combination_therapy import score_combinations, combinations_to_summary
                top_genes = list({m.gene for m in (targetable_mutations or mutations[:3])})
                combos = score_combinations(ranked, mutated_genes=top_genes, cancer_type=cancer_type)
                combination_therapy_data = combinations_to_summary(combos)
                logger.info("[ai] combination suggestions: %d", len(combination_therapy_data))
            except Exception as _combo_exc:
                logger.warning("[ai] combination therapy scoring failed: %s", _combo_exc)

            # Serialise immunotherapy + signature for DB storage
            try:
                imm_profile_data = {
                    "tmb_per_mb": imm_profile.tmb_mutations_per_mb,
                    "tmb_high": imm_profile.tmb_status == "TMB-H",
                    "msi_high": imm_profile.msi_status == "MSI-H",
                    "hrd": imm_profile.hrd_status == "HRD",
                    "pole_mutation": imm_profile.pole_mutated,
                    "mmr_gene_hits": list(imm_profile.mmr_gene_hits),
                    "hrd_gene_hits": list(imm_profile.hrd_gene_hits),
                    "candidates": [
                        {
                            "drug_name": c.drug_name,
                            "drug_class": c.mechanism,
                            "oncokb_level": c.oncokb_level,
                            "indication": c.biomarker_trigger,
                            "evidence_note": c.evidence_note,
                            "rank_score_estimate": c.rank_score_estimate,
                        }
                        for c in imm_candidates
                    ],
                }
            except Exception:
                imm_profile_data = None

            try:
                sig_data = {
                    "dominant_signature": sig_result.dominant_signature,
                    "signature_fraction": sig_result.signature_fraction,
                    "confidence": sig_result.confidence,
                    "mutation_count": sig_result.mutation_count,
                    "all_fractions": sig_result.all_fractions,
                    "implication": {
                        "signature_name": sig_result.implication.signature_name,
                        "drug_class": sig_result.implication.drug_class,
                        "drug_recommendations": sig_result.implication.drug_recommendations,
                        "oncokb_level": sig_result.implication.oncokb_level,
                        "evidence_note": sig_result.implication.evidence_note,
                    } if sig_result.implication else None,
                }
            except Exception:
                sig_data = None

            repurposing_candidates = [
                {
                    "drug_name": d.get("drug_name"),
                    "chembl_id": d.get("chembl_id"),
                    "binding_score": d.get("binding_score"),
                    "opentargets_score": d.get("opentargets_score"),
                    "rank_score": d.get("rank_score", 0.0),
                    "approval_status": "Approved" if d.get("is_approved") else f"Phase {d.get('max_phase', '?')}",
                    "mechanism": d.get("mechanism"),
                    "evidence_sources": d.get("evidence_sources") or [],
                    "matched_terms": d.get("matched_terms") or [],
                }
                for d in ranked
            ]

        # Step 5: Build result with LLM plain-language summary
        with get_sync_session() as db:
            has_target = len(targetable_mutations) > 0
            summary = _generate_summary(
                mutations, targetable_mutations, repurposing_candidates, excluded_candidates
            )

            # Audit trail for the oncology-relevance gate. Recorded even when
            # ranked candidates were still found, so a reviewer can always tell
            # what the filter withheld and check it did not remove a genuine
            # cancer therapy. Empty list is stored as NULL.
            excluded_data = [
                {
                    "drug_name": d.get("drug_name"),
                    "atc_codes": d.get("atc_codes") or [],
                    "reason": d.get("indication_exclusion")
                    or "not classified as an oncology therapy (WHO ATC L01/L02)",
                }
                for d in excluded_candidates
                if d.get("drug_name")
            ]

            # Generate patient-friendly plain-language summary (LLM or template fallback)
            top_drug = (
                repurposing_candidates[0].get("drug_name") if repurposing_candidates else None
            )
            mutations_for_llm = [
                {
                    "gene": m.gene,
                    "hgvs_notation": m.hgvs_notation,
                    "classification": m.classification.value if m.classification else "unknown",
                    "alphamissense_score": getattr(m, "alphamissense_score", None),
                }
                for m in mutations[:5]
            ]
            try:
                plain_summary = asyncio.run(_call_llm_explainer(
                    gene=enrich_gene,
                    has_target=has_target,
                    cancer_type=cancer_type,
                    mutations_summary=mutations_for_llm,
                    top_drug=top_drug,
                    cosmic_count=cosmic_sample_count,
                ))
            except Exception as llm_exc:
                logger.warning("[ai] LLM explainer failed: %s", llm_exc)
                plain_summary = None

            # Degraded-evidence policy (risk_analysis.md F4, open action 4).
            # Applied here, at the moment recommendations would be persisted,
            # rather than at import: the question is what served *this* run.
            # Default policy flags and proceeds; a clinical deployment sets
            # require_current_evidence and gets a refusal instead.
            evidence_withheld_reason: str | None = None
            try:
                from services.oncokb_evidence import (
                    DegradedEvidenceError,
                    enforce_evidence_policy,
                )

                enforce_evidence_policy()
            except DegradedEvidenceError as degraded:
                evidence_withheld_reason = str(degraded)
                logger.error(
                    "[ai] withholding %d drug recommendation(s) for %s: %s",
                    len(repurposing_candidates),
                    submission_id,
                    evidence_withheld_reason,
                )
                repurposing_candidates = []
            except Exception as policy_exc:
                # A broken policy check must not discard a real analysis, but it
                # must be loud. Failing open here matches _capture_evidence_provenance.
                logger.error("[ai] evidence policy check failed: %s", policy_exc)

            result = Result(
                submission_id=submission_id,
                has_targetable_mutation=has_target,
                target_gene=target_gene,
                summary_text=summary,
                plain_language_summary=plain_summary,
                cbioportal_data=cbioportal_data or None,
                cosmic_sample_count=str(cosmic_sample_count) if cosmic_sample_count else None,
                immunotherapy_profile=imm_profile_data if targetable_mutations else None,
                mutational_signature=sig_data if targetable_mutations else None,
                combination_therapy=combination_therapy_data or None,
                excluded_candidates=excluded_data or None,
                # Which evidence table answered, captured now rather than at read
                # time — the table can be refreshed in between, and the reader is
                # asking what produced *this* result. See risk_analysis.md F4.
                evidence_provenance=_capture_evidence_provenance(
                    withheld_reason=evidence_withheld_reason
                ),
                algorithm_version=_capture_algorithm_version(),
            )
            db.add(result)
            db.flush()

            if alphafold_pdb_path and targetable_mutations:
                top_mut = db.get(Mutation, targetable_mutations[0].id)
                if top_mut:
                    top_mut.alphafold_structure_path = alphafold_pdb_path

            for c in repurposing_candidates[:10]:
                candidate = RepurposingCandidate(
                    result_id=result.id,
                    **c,
                )
                db.add(candidate)

            submission = db.get(Submission, submission_id)
            submission.status = SubmissionStatus.complete
            from datetime import datetime, UTC
            submission.completed_at = datetime.now(UTC).replace(tzinfo=None)
            db.commit()

        logger.info(f"[ai] Analysis complete for {submission_id}")

    except Exception as exc:
        logger.error(f"[ai] Analysis failed for {submission_id}: {exc}")
        # Without this a crashed analysis left the submission in awaiting_ai and
        # the progress page polled it forever. Only the last attempt marks it,
        # so a retry still to come is not reported as the end of the job.
        if is_final_attempt(self):
            mark_submission_failed(submission_id, ANALYSIS_FAILURE_REASON)
        raise self.retry(exc=exc)

    # Step 6: Notify patient. Outside the try above: by now the results are
    # stored and the submission is complete, so a failed email must not rerun
    # the analysis or mark readable results as failed. In inline mode the
    # notify task runs inside this call and its failure surfaces here.
    _notify_results_ready(submission_id, patient_id)


def _notify_results_ready(submission_id: str, patient_id: str) -> None:
    from workers.notify_worker import notify_results_ready
    try:
        notify_results_ready.apply_async(
            args=[submission_id, patient_id],
            queue="notify",
        )
    except Exception as exc:
        logger.error(
            "[ai] Results notification failed for %s: %s",
            submission_id, type(exc).__name__,
        )


def _capture_algorithm_version() -> dict | None:
    """Stamp the scoring rules that produced this result.

    Captured here rather than read at request time, because settings can change
    between producing a recommendation and reading it, and the question a reader
    has is which rules produced this one.

    Never fails the analysis. A missing version reads as unrecorded, which is
    honest; raising here would lose a completed result over an audit field.
    """
    try:
        from services.algorithm_version import get_algorithm_version

        return get_algorithm_version()
    except Exception as exc:
        logger.warning("[algorithm] version capture failed: %s", exc)
        return None


def _capture_evidence_provenance(withheld_reason: str | None = None) -> dict | None:
    """Snapshot which actionability table is answering right now.

    Returns None only if the evidence module cannot be reached at all. It never
    raises: provenance is metadata about a result, and failing to record it must
    not discard the result itself. A None here reads downstream as "provenance
    not recorded", which is deliberately not the same as "evidence was current".

    ``withheld_reason`` records that the degraded-evidence policy suppressed the
    drug recommendations for this result. An empty recommendation list produced
    by policy and one produced because nothing scored must not read alike, which
    is the same asymmetry as F3 and F4 themselves.
    """
    try:
        from services.oncokb_evidence import get_evidence_provenance

        provenance = get_evidence_provenance()
    except Exception as exc:
        logger.warning("[ai] could not capture evidence provenance: %s", exc)
        if withheld_reason:
            # The policy decision still has to survive even when provenance
            # capture fails, or the result silently loses the reason it is empty.
            return {
                "path": "not_recorded",
                "is_current": False,
                "recommendations_withheld": True,
                "withheld_reason": withheld_reason,
            }
        return None

    provenance = dict(provenance)
    provenance["recommendations_withheld"] = bool(withheld_reason)
    if withheld_reason:
        provenance["withheld_reason"] = withheld_reason

    if not provenance.get("is_current"):
        logger.warning(
            "[ai] recommendations produced from %s evidence: %s",
            provenance.get("path"),
            provenance.get("caveat"),
        )
    return provenance


def _get_fusion_candidates(submission_id: str) -> list[dict]:
    """Check for RNA-seq fusion output files and return drug candidate dicts.

    Looks for STAR-Fusion and Arriba output files in the local_storage working
    directory for this submission.  Returns an empty list if no fusion files
    are found (VCF-only submissions).
    """
    try:
        from services.rnaseq import parse_star_fusion, parse_arriba_fusions
    except ImportError:
        return []

    base_dir = Path(__file__).resolve().parents[1] / "local_storage" / "openoncology-raw" / submission_id
    fusion_events = []

    star_path = base_dir / "star-fusion.fusion_predictions.tsv"
    if star_path.exists():
        try:
            fusion_events.extend(parse_star_fusion(str(star_path)))
        except Exception as exc:
            logger.warning("[ai] STAR-Fusion parse failed: %s", exc)

    arriba_path = base_dir / "fusions.tsv"
    if arriba_path.exists():
        try:
            fusion_events.extend(parse_arriba_fusions(str(arriba_path)))
        except Exception as exc:
            logger.warning("[ai] Arriba parse failed: %s", exc)

    if not fusion_events:
        return []

    candidates = []
    for event in fusion_events:
        if not event.actionable:
            continue
        # Assign evidence level based on confidence
        level_map = {"HIGH": "LEVEL_1", "MEDIUM": "LEVEL_2", "LOW": "LEVEL_3A"}
        oncokb_level = level_map.get(event.confidence, "LEVEL_3A")
        for drug_name in event.recommended_drugs:
            candidates.append({
                "drug_name": drug_name,
                "chembl_id": None,
                "mechanism": f"Fusion-targeted ({event.fusion_name})",
                "oncokb_level": oncokb_level,
                "is_approved": event.confidence == "HIGH",
                "max_phase": 4 if event.confidence == "HIGH" else 3,
                "binding_score": None,
                "opentargets_score": None,
                "civic_score": None,
                "alphamissense_score": None,
                "evidence_sources": ["rnaseq_fusion", event.source],
                "matched_terms": [event.fusion_name, f"{event.gene1}::{event.gene2}"],
            })

    logger.info("[ai] fusion candidates: %d from %d events", len(candidates), len(fusion_events))
    return candidates


_ONCOKB_LEVEL_ORDER = {
    "LEVEL_1": 7, "LEVEL_2": 6, "LEVEL_3A": 5, "LEVEL_3B": 4,
    "LEVEL_4": 3, "LEVEL_R1": 2, "LEVEL_R2": 1,
}


def _merge_drug_candidates(base: list[dict], extra: list[dict]) -> list[dict]:
    """Merge extra drug candidates into the base list, deduplicating by drug_name.

    When the same drug appears in both lists, the entry with the higher
    OncoKB evidence level (closer to LEVEL_1) is kept.  Extra candidates
    not already in base are appended.
    """
    merged: dict[str, dict] = {}
    for drug in base:
        name = (drug.get("drug_name") or "").lower()
        if name:
            merged[name] = drug

    for drug in extra:
        name = (drug.get("drug_name") or "").lower()
        if not name:
            continue
        if name not in merged:
            merged[name] = drug
        else:
            existing_level = _ONCOKB_LEVEL_ORDER.get(
                merged[name].get("oncokb_level") or "", 0
            )
            new_level = _ONCOKB_LEVEL_ORDER.get(drug.get("oncokb_level") or "", 0)
            if new_level > existing_level:
                merged[name] = drug

    return list(merged.values())


def _run_alphamissense(gene: str, hgvs: str | None) -> float | None:
    """Look up AlphaMissense pathogenicity score from pre-computed scores DB.

    Converts HGVS protein notation (p.Arg175His → R175H) before lookup.
    Falls back to None if the scores DB is not available.
    """
    from ai.alphamissense.classify import classifier

    if hgvs is None:
        return None

    # Strip "p." prefix and convert 3-letter AA codes to 1-letter
    protein_variant = _hgvs_to_short(hgvs)
    if protein_variant is None:
        return None

    # We need the UniProt ID — derive from gene name via a simple mapping.
    # In production this should be a full gene→UniProt lookup table.
    uniprot_id = _gene_to_uniprot(gene)
    if uniprot_id is None:
        return None

    score = classifier.score(uniprot_id, protein_variant)
    if score is not None:
        logger.info("[alphamissense] %s %s → %.3f", gene, protein_variant, score)
    return score


def _hgvs_to_short(hgvs_p: str) -> str | None:
    """Convert p.Arg175His → R175H, or pass through if already short form."""
    import re

    _AA3 = {
        "Ala": "A", "Arg": "R", "Asn": "N", "Asp": "D", "Cys": "C",
        "Gln": "Q", "Glu": "E", "Gly": "G", "His": "H", "Ile": "I",
        "Leu": "L", "Lys": "K", "Met": "M", "Phe": "F", "Pro": "P",
        "Ser": "S", "Thr": "T", "Trp": "W", "Tyr": "Y", "Val": "V",
        "Ter": "*",
    }
    variant = hgvs_p.lstrip("p.")
    # Already short form e.g. "R175H"
    if re.match(r"^[A-Z\*]\d+[A-Z\*]$", variant):
        return variant
    # Three-letter form e.g. "Arg175His"
    m = re.match(r"^([A-Z][a-z]{2})(\d+)([A-Z][a-z]{2}|\*)$", variant)
    if m:
        ref = _AA3.get(m.group(1))
        alt = _AA3.get(m.group(3), m.group(3))
        if ref:
            return f"{ref}{m.group(2)}{alt}"
    return None


def _evidence_variant_name(hgvs_p: str | None) -> str | None:
    """Return the variant name to ask the evidence sources about.

    `_hgvs_to_short` answers for a single amino acid substitution and a stop
    code, and None for everything else. Passing that None on left the evidence
    lookup and the indication check asking about a blank variant, which
    matched the first entry stored for the gene and failed every rule that
    requires a fusion or exon 14 skipping. The reported name is the answer for
    those classes, so it is what gets passed on; the short form is still
    preferred where it exists, because the tables and aliases are written
    around it.

    None means there is no name at all, which is not the same as a name
    nothing recognises. A name nothing recognises returns no drugs.
    """
    if not hgvs_p or not hgvs_p.strip():
        return None
    return _hgvs_to_short(hgvs_p) or hgvs_p.strip()


def _targetable_variant_labels(targetable) -> str:
    """Name the variants a report found nothing for.

    An empty drug list for a variant whose name the evidence table does not
    hold must read as that variant having no match, not as the gene having
    none, so the variant is named where the report says it came up empty.
    """
    labels = []
    for mutation in targetable:
        variant = _evidence_variant_name(getattr(mutation, "hgvs_notation", None))
        labels.append(f"{mutation.gene} {variant}" if variant else f"{mutation.gene} (unnamed variant)")
    return ", ".join(labels) if labels else "variant not named"


def _partition_compound_resistance(
    candidates: list[dict],
    gene: str,
    alterations: list[str],
) -> tuple[list[dict], list[dict]]:
    """Split out candidates the compound-resistance table rules out.

    services.oncokb_evidence.annotate_compound_resistance holds the rules
    (EGFR T790M with C797S, ABL1 T315I compounds). It was only ever called
    from a script, so the app offered a drug the patient's own second variant
    makes useless. A resistant drug is not a lower-ranked option, so it leaves
    the candidate list entirely and is returned with its reason for the
    withheld section of the report.
    """
    if not candidates or not gene or len(alterations) < 2:
        return list(candidates), []

    try:
        from services.oncokb_evidence import annotate_compound_resistance
    except Exception as exc:  # noqa: BLE001 - never fail a case on the table
        logger.warning("[ai] compound resistance table unavailable (%s)", exc)
        return list(candidates), []

    try:
        annotated = annotate_compound_resistance(
            [dict(c) for c in candidates], gene, alterations
        )
    except Exception as exc:  # noqa: BLE001 - never fail a case on the table
        logger.warning("[ai] compound resistance annotation failed (%s)", exc)
        return list(candidates), []

    variant_note = " + ".join(
        (_hgvs_to_short(a) or a.strip()) for a in alterations if a and a.strip()
    )
    keep: list[dict] = []
    resistant: list[dict] = []
    for candidate in annotated:
        level = str(candidate.get("oncokb_level") or "").upper()
        if candidate.get("_compound_resistance") and "R" in level.replace("LEVEL_", ""):
            resistant.append({
                **candidate,
                "indication_exclusion": (
                    f"resistant for {gene} {variant_note}: the compound "
                    f"resistance table records {level} for this drug"
                ),
            })
        else:
            keep.append(candidate)

    if resistant:
        logger.warning(
            "[ai] %d candidate(s) withheld as resistant for %s %s: %s",
            len(resistant), gene, variant_note,
            ", ".join(str(d.get("drug_name")) for d in resistant),
        )
    return keep, resistant


def _gene_to_uniprot(gene: str) -> str | None:
    """Return UniProt accession for cancer-relevant genes.

    Covers the top 150+ oncogenes and tumour suppressors from:
      - COSMIC Cancer Gene Census v100 (Tier 1 and 2)
      - OncoKB Level 1/2 actionable genes
      - TCGA PanCancer Atlas significantly mutated genes

    Genes not in this table fall back to a live UniProt REST lookup.
    """
    _MAP = {
        # Core oncogenes
        "TP53": "P04637",   "KRAS": "P01116",   "BRAF": "P15056",
        "EGFR": "P00533",   "PIK3CA": "P42336",  "PTEN": "P60484",
        "APC": "P25054",    "BRCA1": "P38398",   "BRCA2": "P51587",
        "CDKN2A": "P42771", "RB1": "P06400",     "MYC": "P01106",
        "ERBB2": "P04626",  "VHL": "P40337",     "MLH1": "P40692",
        "MTOR": "P42345",   "IDH1": "O75874",    "IDH2": "P48735",
        "FLT3": "P36888",   "KIT": "P10721",     "ABL1": "P00519",
        "BCR": "P11274",    "ALK": "Q9UM73",     "RET": "P07949",
        "MET": "P08581",    "NRAS": "P01111",    "HRAS": "P01112",
        "JAK2": "O60674",   "NPM1": "P06748",    "DNMT3A": "Q9Y6K1",
        # Kinases & receptors
        "FGFR1": "P11362",  "FGFR2": "P21802",   "FGFR3": "P22607",
        "FGFR4": "P22455",  "PDGFRA": "P16234",  "PDGFRB": "P09619",
        "CSF1R": "P07333",  "VEGFR2": "P35968",  "KDR": "P35968",
        "ERBB3": "P21860",  "ERBB4": "Q15303",   "IGF1R": "P08069",
        "INSR": "P06213",   "EPHA2": "P29317",   "EPHB4": "P54760",
        "AXL": "P30530",    "TYRO3": "Q06418",   "MERTK": "Q12866",
        "ROS1": "P08922",   "NTRK1": "P04629",   "NTRK2": "Q16620",
        "NTRK3": "Q16288",  "DDR1": "Q08345",    "DDR2": "O15944",
        "JAK1": "P23458",   "JAK3": "P52333",    "TYK2": "P29597",
        # RAS pathway
        "RAF1": "P04049",   "MAP2K1": "Q02750",  "MAP2K2": "P36507",
        "MAPK1": "P28482",  "MAPK3": "P27361",   "NF1": "P21359",
        "RASA1": "P20936",  "RALGDS": "Q12967",  "TIAM1": "Q13009",
        # PI3K / AKT / mTOR
        "PIK3CB": "P42338", "PIK3CD": "O00329",  "PIK3R1": "P27986",
        "PIK3R2": "O00459", "AKT1": "P31749",    "AKT2": "P31751",
        "AKT3": "Q9Y243",   "TSC1": "Q92574",    "TSC2": "P49815",
        "RHEB": "Q15382",   "STK11": "Q15831",   "PRKAA1": "Q13131",
        # Transcription factors
        "MYCN": "P04198",   "MYCL": "P12524",    "MAX": "P61244",
        "JUN": "P05412",    "FOS": "P01100",     "FOSL1": "P15407",
        "ATF1": "P18846",   "CREB1": "P16220",   "NFE2L2": "Q16236",
        "KEAP1": "Q14145",  "YAP1": "P46937",    "WWTR1": "Q9GZV5",
        # Cell cycle
        "CCND1": "P24385",  "CCND2": "P30279",   "CCND3": "P30281",
        "CCNE1": "P24864",  "CDK4": "P11802",    "CDK6": "Q00534",
        "CDK2": "P24941",   "CDKN1A": "P38936",  "CDKN1B": "P46527",
        "CDKN2B": "P42772",
        # Apoptosis
        "BCL2": "P10415",   "BCL2L1": "Q07817",  "MCL1": "Q07820",
        "BAX": "Q07812",    "BAD": "Q92934",     "BID": "P55957",
        "CASP3": "P42574",  "CASP8": "Q14790",   "CASP9": "P55211",
        "BIRC5": "O15392",  "MDM2": "Q00987",    "MDM4": "O15151",
        # Chromatin / epigenetic
        "EZH2": "Q15910",   "EZH1": "Q92800",    "KDM5C": "P41229",
        "KDM6A": "O15550",  "ARID1A": "O14497",  "ARID2": "Q68CP9",
        "SMARCA4": "P51532","SMARCB1": "Q12824",  "SMARCC1": "Q92922",
        "CREBBP": "Q92793", "EP300": "Q09472",   "KMT2A": "Q03164",
        "KMT2C": "Q8NEZ4",  "KMT2D": "O14686",   "KMT2B": "Q9UMN6",
        "SETD2": "Q9BYW2",  "ASXL1": "Q8IXJ9",  "ASXL2": "Q76L83",
        "DNMT1": "P26358",  "TET2": "Q6N021",    "IDH3A": "P50213",
        # Splicing / RNA biology
        "SF3B1": "O75533",  "U2AF1": "Q01081",   "SRSF2": "Q01130",
        "RBM10": "P98175",  "HNRNPK": "P61978",
        # DDR / DNA repair
        "ATM": "Q13315",    "ATR": "Q13535",     "CHEK1": "O14757",
        "CHEK2": "O96017",  "PALB2": "Q86YC2",   "RAD51": "Q06609",
        "RAD51C": "O43502", "MLH3": "Q9UHC1",    "MSH2": "P43246",
        "MSH6": "P52701",   "PMS2": "P54278",    "POLE": "Q07864",
        "BRIP1": "Q9BX63",  "FANCD2": "O15360",
        # Haematological malignancy
        "RUNX1": "Q01196",  "CBFB": "Q13951",    "PML": "P29590",
        "RARA": "P10276",   "NPM1": "P06748",    "CEBPA": "P49715",
        "TET2": "Q6N021",   "WT1": "P19544",     "GATA1": "P15976",
        "GATA2": "P23769",  "ETV6": "P41212",    "ERG": "P11308",
        "EVI1": "Q03112",
        # Immune / immunotherapy
        "CD274": "Q9NZQ7",  "PDCD1LG2": "Q9BQ51","PDCD1": "Q15116",
        "CTLA4": "P16410",  "LAG3": "P18627",    "HAVCR2": "Q8TDQ0",
        "TMB": None,  # tumour mutational burden — no single gene
        # Wnt
        "CTNNB1": "P35222", "AXIN1": "O15169",   "AXIN2": "O15270",
        "RNF43": "Q68DV7",  "ZNRF3": "Q9ULT6",
    }
    result = _MAP.get(gene.upper())
    if result is not None:
        return result

    # Live fallback: query UniProt REST API for genes not in the static map
    try:
        import urllib.request
        import json
        url = (
            f"https://rest.uniprot.org/uniprotkb/search"
            f"?query=gene_exact:{gene}+AND+organism_id:9606+AND+reviewed:true"
            f"&fields=accession&format=json&size=1"
        )
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read())
            hits = data.get("results") or []
            if hits:
                acc = hits[0].get("primaryAccession")
                if acc:
                    logger.info("[gene_uniprot] Live lookup %s → %s", gene, acc)
                    return acc
    except Exception as exc:
        logger.debug("[gene_uniprot] Live lookup failed for %s: %s", gene, exc)

    return None


def _query_oncokb(
    gene: str, hgvs: str | None, cancer_type: str | None = None
) -> dict | None:
    """Query OncoKB for a clinical actionability level.

    Kept returning `dict | None` so existing callers are unaffected. Callers
    that need to tell "no evidence" apart from "could not ask" should use
    _query_oncokb_with_status instead (risk_analysis.md F3).
    """
    data, _status = _query_oncokb_with_status(gene, hgvs, cancer_type)
    return data


def _query_oncokb_with_status(
    gene: str, hgvs: str | None, cancer_type: str | None = None
) -> "tuple[dict | None, EvidenceLookupStatus]":
    """Query OncoKB and report whether the question could be asked at all.

    Returns the annotation and the lookup status. With a token, the live API
    answers, and a failed request is `unavailable`: a source that was reachable
    in principle and was not reached this time. Without a token the curated
    static table answers and the status says so (OO-27); before that, nothing
    answered and every submission ended in no_targetable_mutation.
    Requires a free academic API token from oncokb.org for the live path.
    """
    import httpx
    from config import settings
    from models.mutation import EvidenceLookupStatus

    if not settings.oncokb_api_token:
        return _query_static_table(gene, hgvs, cancer_type)

    try:
        resp = httpx.get(
            "https://www.oncokb.org/api/v1/annotate/mutations/byProteinChange",
            params={"hugoSymbol": gene, "alteration": hgvs or ""},
            headers={"Authorization": f"Bearer {settings.oncokb_api_token}"},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        sensitive = data.get("highestSensitiveLevel")
        resistance = data.get("highestResistanceLevel")
        return {
            "level": _to_oncokb_level(sensitive or resistance),
            "sensitive_level": _to_oncokb_level(sensitive),
            "resistance_level": _to_oncokb_level(resistance),
            "treatments": _extract_oncokb_treatment_names(data.get("treatments") or []),
            "lookup_ok": True,
        }, EvidenceLookupStatus.ok
    except Exception as exc:
        logger.warning(f"[oncokb] Query failed: {exc}")
        return None, EvidenceLookupStatus.unavailable


def _query_static_table(
    gene: str, hgvs: str | None, cancer_type: str | None = None
) -> "tuple[dict | None, EvidenceLookupStatus]":
    """Actionability from the curated table, for deployments with no token.

    Same shape as the live answer, so Step 2 treats both alike. A variant with
    no protein change is not looked up: the table falls back to gene level, and
    that would mark every variant in the gene targetable. A table with no entry
    for the variant is a checked negative, not a failure.
    """
    from models.mutation import EvidenceLookupStatus

    if not hgvs:
        return None, EvidenceLookupStatus.not_attempted
    try:
        from services.oncokb_evidence import get_all_drugs_for_variant_live

        table = get_all_drugs_for_variant_live(gene, hgvs, cancer_type=cancer_type) or {}
    except Exception as exc:
        logger.warning("[oncokb] static table lookup failed for %s %s: %s", gene, hgvs, exc)
        return None, EvidenceLookupStatus.unavailable

    def _best(levels: list[str]) -> str | None:
        return max(levels, key=lambda lvl: _ONCOKB_LEVEL_ORDER.get(lvl, 0), default=None)

    levels = {drug: str(level).upper() for drug, level in table.items()}
    sensitive = [lvl for lvl in levels.values() if not lvl.startswith("LEVEL_R")]
    resistance = [lvl for lvl in levels.values() if lvl.startswith("LEVEL_R")]
    best_sensitive, best_resistance = _best(sensitive), _best(resistance)
    return {
        "level": _to_oncokb_level(best_sensitive or best_resistance),
        "sensitive_level": _to_oncokb_level(best_sensitive),
        "resistance_level": _to_oncokb_level(best_resistance),
        "treatments": sorted(d for d, lvl in levels.items() if not lvl.startswith("LEVEL_R")),
        "lookup_ok": True,
    }, EvidenceLookupStatus.static_table


def _to_oncokb_level(raw: object) -> "OncoKBLevel":
    """Map OncoKB's wire format onto the OncoKBLevel enum.

    The API answers with "LEVEL_1" / "LEVEL_R1"; the enum stores "1" / "R1".
    Assigning the wire string straight onto Mutation.oncokb_level fails, and
    every downstream comparison against an enum member silently evaluates
    False, which is how targetability and resistance both stopped working on
    this path. Anything unrecognised becomes `unknown` rather than raising,
    because a level we cannot parse must not be read as actionable.
    """
    from models.mutation import OncoKBLevel

    if isinstance(raw, OncoKBLevel):
        return raw
    text = str(raw or "").strip().upper()
    if not text:
        return OncoKBLevel.unknown
    if text.startswith("LEVEL_"):
        text = text[len("LEVEL_"):]
    try:
        return OncoKBLevel(text)
    except ValueError:
        logger.warning("[oncokb] unrecognised level %r; treating as unknown", raw)
        return OncoKBLevel.unknown


def _extract_oncokb_treatment_names(treatments: object) -> list[str]:
    names: set[str] = set()

    def _walk(node: object) -> None:
        if isinstance(node, dict):
            drug_name = node.get("drugName")
            if isinstance(drug_name, str) and drug_name.strip():
                names.add(drug_name.strip())

            drug_value = node.get("drug")
            if isinstance(drug_value, str) and drug_value.strip():
                names.add(drug_value.strip())
            elif isinstance(drug_value, dict):
                nested_name = drug_value.get("drugName") or drug_value.get("name")
                if isinstance(nested_name, str) and nested_name.strip():
                    names.add(nested_name.strip())

            for value in node.values():
                if isinstance(value, (dict, list, tuple)):
                    _walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                _walk(item)

    _walk(treatments)
    return sorted(names)


def _merge_candidate(candidate_bank: dict[str, dict], candidate: dict) -> None:
    chembl_id = candidate.get("chembl_id")
    drug_name = (candidate.get("drug_name") or "").strip()
    if not chembl_id and not drug_name:
        return

    key = chembl_id or drug_name.lower()
    existing = candidate_bank.get(key)
    if not existing:
        candidate_bank[key] = candidate
        return

    existing_sources = set(existing.get("evidence_sources") or [])
    existing_sources.update(candidate.get("evidence_sources") or [])
    existing["evidence_sources"] = sorted(existing_sources)

    existing_terms = set(existing.get("matched_terms") or [])
    existing_terms.update(candidate.get("matched_terms") or [])
    if existing_terms:
        existing["matched_terms"] = sorted(existing_terms)

    for field in (
        "drug_name",
        "chembl_id",
        "mechanism",
        "action_type",
        "max_phase",
        "is_approved",
        "opentargets_score",
        "smiles",
        "ro5_pass",
    ):
        if existing.get(field) in (None, "", [], {}):
            existing[field] = candidate.get(field)

    current_score = float(existing.get("opentargets_score") or 0)
    new_score = float(candidate.get("opentargets_score") or 0)
    if new_score > current_score:
        existing["opentargets_score"] = new_score


def _apply_candidate_pool_policy(
    drugs: list[dict],
    gene: str,
    variant: str | None,
    alphamissense_score: float | None = None,
) -> list[dict]:
    """Decide which candidates are eligible to be ranked.

    Two policies, and the difference is measurable rather than a matter of
    taste. See docs/BENCHMARK_NCI_MATCH.md.

      tier2           Rank everything the repurposing sources returned, with
                      evidence-table levels stamped on. What this system has
                      always done.
      evidence_first  When the actionability table has an answer for this
                      variant, rank only those drugs. Fall back to the full
                      repurposing pool when it does not.

    The two are identical whenever the table is empty, so they can only differ
    where the table has something to say. On the FDA-label answer key, which is
    built from approved indications and is independent of every source this
    engine reads, evidence_first scored 15.1 percentage points higher on
    Precision@3, 95% CI [5.6, 26.2], winning 7 cases and losing none, sign test
    p = 0.016. On NCI-MATCH arms it converted 12 exact hits into 15.

    The mechanism is that a broad target-derived pool dilutes a three-slot cut:
    dozens of candidates score similarly, and the specific drug the evidence
    names gets displaced by something merely plausible for the same target.

    Default is `evidence_first` as of 2026-08-19, a maintainer decision taken on
    that evidence. What improves is drug identity within the top three on
    approved indications. What is not established is any patient outcome, which
    no benchmark here measures.

    The residual risk runs opposite to the gain. This replaces the pool rather
    than reordering it, so where the table holds a stale or wrong answer the
    broader repurposing pool no longer sits underneath it. Every gene measured
    was an approved indication, where a curated table should be right; emerging
    and off-label biomarkers are the untested regime. Setting `tier2` restores
    the previous behaviour exactly.

    Enrichment is preserved either way. Under evidence_first the table decides
    membership, and any repurposing metadata already gathered for a member drug
    (SMILES, binding score, phase) is merged in rather than discarded.
    """
    from config import settings

    policy = getattr(settings, "candidate_pool_policy", "tier2")
    if policy != "evidence_first":
        return drugs

    # No variant name means no variant-specific question can be asked. The
    # repurposing pool underneath is gene-derived, so returning it here would
    # hand out another variant's drugs under this variant's heading, which is
    # the failure this guard exists to stop. An empty pool reads downstream as
    # no matched evidence for this variant, which is the honest answer.
    if not (variant or "").strip():
        logger.warning(
            "[pool] no usable variant name for %s; no matched evidence for "
            "this variant", gene,
        )
        return []

    try:
        from services.oncokb_evidence import get_all_drugs_for_variant_live

        table = get_all_drugs_for_variant_live(
            gene, variant or "", cancer_type=None,
            alphamissense_score=alphamissense_score,
        ) or {}
    except Exception as exc:
        logger.warning(
            "[pool] evidence lookup failed for %s %s (%s); keeping the "
            "repurposing pool", gene, variant, exc,
        )
        return drugs

    if not table:
        return drugs

    def _key(name: str) -> str:
        return "".join(ch for ch in (name or "").lower() if ch.isalnum())

    enrichment = {_key(d.get("drug_name") or ""): d for d in drugs}
    pool: list[dict] = []
    for drug_name, level in table.items():
        level_text = str(level)
        # Resistance markers are evidence against a drug, never a candidate.
        if "LEVEL_R" in level_text.upper():
            continue
        merged = dict(enrichment.get(_key(drug_name)) or {})
        merged["drug_name"] = merged.get("drug_name") or drug_name
        merged["oncokb_level"] = level

        # Approval is derived from the level, never assumed. LEVEL_1 and
        # LEVEL_2 are FDA-approved or standard-of-care; LEVEL_3A, 3B and 4 are
        # compelling evidence for agents that are still investigational.
        #
        # Defaulting every table drug to approved bypassed the approved-only
        # filter this engine relies on, and the clinical gate caught it: TP53
        # R248W is a negative control with no approved therapy, and the dump
        # carries "TP53 R248W Any Solid Tumor LEVEL_3A APR-246". APR-246 is
        # investigational, so asserting approval put it in a patient's top
        # three as a high-confidence recommendation.
        #
        # A drug enriched from the repurposing sources keeps their answer,
        # which is measured rather than inferred; only table-only drugs fall
        # back to the level.
        approved_by_level = level_text.upper() in ("LEVEL_1", "LEVEL_2", "LEVEL_2A", "LEVEL_2B")
        merged.setdefault("is_approved", approved_by_level)
        merged.setdefault("max_phase", 4 if approved_by_level else None)
        pool.append(merged)

    if not pool:
        return drugs
    logger.info(
        "[pool] evidence_first: %d table candidates for %s replace a pool of %d",
        len(pool), gene, len(drugs),
    )
    return pool


def _query_repurposing_candidates(
    gene: str,
    protein_variant: str | None = None,
    hgvs: str | None = None,
    cancer_type: str | None = None,
    submission_id: str = "unknown",
) -> tuple[list[dict], str | None, list[dict]]:
    """Query multiple evidence sources for FDA-approved repurposing candidates.

    Sources queried (in priority order):
      1. OpenTargets — clinical drug candidates with approval status
      2. DGIdb       — drug-gene interaction database (FDA-approved filter)
      3. CIViC       — clinical interpretations of variants in cancer
      4. OncoKB      — oncology knowledge base treatments

    All candidates are filtered to FDA-approved (max_phase == 4 / is_approved).
    Non-approved drugs are excluded from the final output to ensure clinical safety.

    When protein_variant is provided and AlphaFold Server is reachable, the
    mutated protein structure is folded first and passed to DiffDock for
    mutation-specific binding scores.

    Returns (drugs, alphafold_pdb_path, excluded). pdb_path is None if AlphaFold
    failed. `excluded` holds the candidates the oncology-relevance gate removed,
    returned rather than dropped so the caller can record what was withheld and
    why. A filter that stands between a patient and a treatment option should
    leave an audit trail, not just a log line.
    """
    from services.opentargets import get_target_id, get_drugs_for_target
    from services.chembl import get_molecule, search_molecule_by_name
    from services.civic import get_civic_evidence
    from services.dgidb import get_interactions as get_dgidb_interactions

    # Guarded, following services/drug_discovery.py. This import was
    # unguarded, and because api/ai/ and the repo-root ai/ were both regular
    # packages, whichever landed first on sys.path shadowed the other. With
    # api/ first this raised ModuleNotFoundError before the function did any
    # work, so the entire repurposing tier returned nothing outside the
    # container, where the Dockerfile merges the two directories on disk.
    # See risk_analysis.md F15.
    #
    # The packages are namespace packages now and this resolves, but a docking
    # score is an enrichment on a candidate, not the reason the candidate
    # exists. Losing it must degrade a recommendation, never delete it.
    try:
        from ai.diffdock.score import score_binding
    except ModuleNotFoundError:
        score_binding = None
        logger.warning(
            "[repurpose] DiffDock module unavailable; candidates keep their "
            "evidence but carry no binding score"
        )

    async def _fetch() -> tuple[list[dict], str | None, list[dict]]:
        # ── Source 1: OpenTargets (expanded to 50 drugs) ─────────────────────
        ensg_id = await get_target_id(gene)
        ot_drugs = await get_drugs_for_target(ensg_id, max_drugs=50) if ensg_id else []
        if not ensg_id:
            logger.warning("[opentargets] No Ensembl ID for gene %s", gene)
        else:
            logger.info("[opentargets] %d drugs found for %s", len(ot_drugs), gene)

        # ── Source 2: DGIdb (FDA-approved drug-gene interactions) ─────────────
        dgidb_interactions = await get_dgidb_interactions(gene, approved_only=True)
        logger.info("[dgidb] %d approved interactions for %s", len(dgidb_interactions), gene)

        # ── Source 3: CIViC / OncoKB supplemental names ──────────────────────
        variant_name = _evidence_variant_name(hgvs)
        civic_evidence = await get_civic_evidence(gene, variant_name) if variant_name else None
        oncokb_annotation = _query_oncokb(gene, hgvs, cancer_type)

        candidate_bank: dict[str, dict] = {}

        # Add OpenTargets drugs
        for drug in ot_drugs:
            enriched = {
                **drug,
                "evidence_sources": ["OpenTargets"],
                "matched_terms": [drug.get("drug_name")] if drug.get("drug_name") else [],
            }
            _merge_candidate(candidate_bank, enriched)

        # Add DGIdb interactions (already filtered to approved)
        for interaction in dgidb_interactions:
            enriched = {
                **interaction,
                "evidence_sources": interaction.get("evidence_sources") or ["DGIdb"],
            }
            _merge_candidate(candidate_bank, enriched)

        civic_drug_names = {
            drug.get("name", "").strip()
            for item in (civic_evidence or [])
            for drug in (item.get("drugs") or [])
            if isinstance(drug, dict) and drug.get("name")
        }

        oncokb_drug_names = {
            name.strip()
            for name in ((oncokb_annotation or {}).get("treatments") or [])
            if isinstance(name, str) and name.strip()
        }

        supplemental_drug_names = sorted(civic_drug_names | oncokb_drug_names)
        if supplemental_drug_names:
            logger.info(
                "[repurpose] %d supplemental drug names found for %s via CIViC/OncoKB",
                len(supplemental_drug_names),
                gene,
            )

        for name in supplemental_drug_names[:25]:
            matches = await search_molecule_by_name(name, limit=3)
            for match in matches:
                chembl_id = match.get("chembl_id")
                if not chembl_id:
                    continue
                molecule = await get_molecule(chembl_id)
                # Only add if FDA-approved (max_phase == 4)
                phase = (molecule or {}).get("max_phase", match.get("max_phase", 0))
                is_approved_flag = (molecule or {}).get("is_approved", False) or (phase == 4)
                if not is_approved_flag:
                    continue
                _merge_candidate(
                    candidate_bank,
                    {
                        "drug_name": match.get("preferred_name") or name,
                        "chembl_id": chembl_id,
                        "mechanism": "Evidence-supported repurposing candidate",
                        "action_type": None,
                        "max_phase": phase,
                        "is_approved": is_approved_flag,
                        "opentargets_score": 0.0,
                        "smiles": (molecule or {}).get("smiles"),
                        "ro5_pass": (molecule or {}).get("ro5_pass"),
                        "matched_terms": [name],
                        "evidence_sources": sorted(
                            [
                                source
                                for source in (
                                    "CIViC" if name in civic_drug_names else None,
                                    "OncoKB" if name in oncokb_drug_names else None,
                                    "ChEMBL",
                                )
                                if source
                            ]
                        ),
                    },
                )

        # ── AlphaFold: sequence → mutated structure ──────────────────────────
        pre_folded_pdb_key = None
        uniprot_id = _gene_to_uniprot(gene)
        if protein_variant:
            try:
                from ai.services.alphafold import (
                    get_uniprot_sequence,
                    apply_mutation,
                    fold_sequence,
                    cif_to_pdb,
                )
                canonical_seq = await get_uniprot_sequence(gene)
                mutated_seq = apply_mutation(canonical_seq, protein_variant)
                cif_path = await fold_sequence(mutated_seq, submission_id, gene)
                if cif_path:
                    from services.storage import _get_s3
                    s3 = _get_s3()
                    cif_bytes = s3.get_object(
                        Bucket="openoncology-vcf", Key=cif_path
                    )["Body"].read()
                    pre_folded_pdb_key = cif_to_pdb(cif_bytes, submission_id, gene)
                    if pre_folded_pdb_key:
                        logger.info("[alphafold] PDB ready for DiffDock: %s", pre_folded_pdb_key)
                    else:
                        logger.warning("[alphafold] CIF→PDB failed — DiffDock using EBI structure")
                else:
                    logger.info("[alphafold] Server unavailable — DiffDock will use EBI structure")
            except Exception as af_exc:
                logger.warning("[alphafold] Fold pipeline failed: %s", af_exc)

        merged_drugs = list(candidate_bank.values())

        # ── Enrich with ChEMBL SMILES + confirm FDA approval ─────────────────
        fda_approved_candidates = []
        for drug in merged_drugs:
            chembl_id = drug.get("chembl_id")
            if chembl_id:
                mol = await get_molecule(chembl_id)
                if mol:
                    drug["smiles"] = mol.get("smiles")
                    drug["max_phase"] = mol.get("max_phase") or drug.get("max_phase", 0)
                    drug["is_approved"] = mol.get("is_approved", False)
                    drug["ro5_pass"] = mol.get("ro5_pass", True)

            # ── FDA-APPROVED FILTER: only include max_phase == 4 or is_approved ─
            is_approved = drug.get("is_approved", False)
            max_phase = drug.get("max_phase", 0)
            if not is_approved and max_phase != 4:
                logger.debug(
                    "[repurpose] Excluding non-approved candidate: %s (phase=%s)",
                    drug.get("drug_name"),
                    max_phase,
                )
                continue

            if drug.get("smiles") and uniprot_id and score_binding is not None:
                drug["binding_score"] = score_binding(
                    uniprot_id, drug["smiles"], chembl_id,
                    pre_folded_structure=pre_folded_pdb_key,
                )
            if drug.get("evidence_sources"):
                source_note = "/".join(drug["evidence_sources"])
                mechanism = drug.get("mechanism") or ""
                if source_note not in mechanism:
                    drug["mechanism"] = f"{mechanism} [{source_note}]".strip()

            fda_approved_candidates.append(drug)

        logger.info(
            "[repurpose] %d FDA-approved candidates for %s (from pool of %d)",
            len(fda_approved_candidates),
            gene,
            len(merged_drugs),
        )

        # Oncology-relevance gate. "FDA-approved" alone is not a therapeutic
        # rationale: DGIdb/OpenTargets will happily return any approved drug
        # with a recorded gene interaction, which previously surfaced cardiac
        # glycosides (digitoxin, deslanoside), a beta blocker (atenolol),
        # ascorbic acid and BPH drugs to cancer patients as ranked candidates.
        # Drops only on positive WHO ATC evidence of a non-oncology class;
        # an unknown or unclassified drug is kept. See services/oncology_atc.py.
        non_oncology: list[dict] = []
        try:
            from services.oncology_atc import partition_candidates

            fda_approved_candidates, non_oncology = partition_candidates(
                fda_approved_candidates, allow_network=False
            )
            if non_oncology:
                logger.info(
                    "[repurpose] excluded %d non-oncology candidate(s) for %s: %s",
                    len(non_oncology), gene,
                    ", ".join(d.get("drug_name", "?") for d in non_oncology[:5]),
                )
        except Exception as exc:  # noqa: BLE001 - never fail a case on the gate
            logger.warning("[repurpose] oncology gate unavailable (%s); unfiltered", exc)

        return fda_approved_candidates, pre_folded_pdb_key, non_oncology

    drugs, pdb_path, excluded = asyncio.run(_fetch())
    return drugs, pdb_path, excluded


def _run_diffdock(chembl_id: str | None, gene: str, hgvs: str | None) -> float | None:
    """DiffDock is now called inside _query_opentargets per drug. This stub is kept
    for backward compatibility but is no longer called directly."""
    return None


def _generate_summary(mutations, targetable, repurposing, excluded=None) -> str:
    """Generate a technical summary for oncologist review.

    Three outcomes are reported separately, because they call for different
    next steps and used to collapse into the same optimistic wording:

      1. no targetable mutation was found
      2. a targetable mutation was found, but no approved cancer therapy
         matched it
      3. a targetable mutation was found and candidate drugs were ranked

    Case 2 previously rendered as "Top candidate drugs: currently being
    analyzed", which reads as work still in progress. The search had in fact
    finished and returned nothing. That case became more common once the
    oncology-relevance gate started removing non-cancer drugs from Tier 2
    (see services/oncology_atc.py), so it has to say plainly that we looked
    and came up empty. An empty result is only an improvement over
    recommending digitoxin if it is labelled as an empty result.
    """
    total = len(mutations)
    n_target = len(targetable)
    excluded = excluded or []

    if n_target == 0:
        return (
            f"We analyzed your DNA sample and found {total} genetic variation(s). "
            "None of these mutations currently have known targeted treatment options. "
            "This does not mean treatment is unavailable. Your oncologist can advise "
            "on other options."
        )

    genes = ", ".join(m.gene for m in targetable)
    drug_names = [r["drug_name"] for r in repurposing[:3] if r.get("drug_name")]

    if not drug_names:
        parts = [
            f"We found {n_target} targetable mutation(s) in genes: {genes}.",
            "We completed the drug search and did not find an approved cancer "
            "therapy matching these mutations.",
            "No matched evidence for this variant: "
            f"{_targetable_variant_labels(targetable)}.",
        ]
        not_oncology = [d for d in excluded if not d.get("indication_exclusion")]
        not_indicated = [d for d in excluded if d.get("indication_exclusion")]
        if not_oncology:
            names = ", ".join(
                d.get("drug_name") for d in not_oncology[:3] if d.get("drug_name")
            )
            parts.append(
                f"{len(not_oncology)} drug(s) that interact with these genes were set "
                f"aside because they are not cancer treatments ({names})."
            )
        if not_indicated:
            names = ", ".join(
                d.get("drug_name") for d in not_indicated[:3] if d.get("drug_name")
            )
            parts.append(
                f"{len(not_indicated)} cancer drug(s) were set aside because their "
                f"approval does not cover this mutation, cancer type or line of "
                f"therapy ({names})."
            )
        parts.append(
            "Clinical trials and custom drug discovery may still apply. "
            "Please review this report with a qualified oncologist."
        )
        return " ".join(parts)

    return (
        f"We found {n_target} targetable mutation(s) in genes: {genes}. "
        "These mutations may be treatable with existing or repurposed drugs. "
        f"Top candidate drugs: {', '.join(drug_names)}. "
        "Please review this report with a qualified oncologist before making any "
        "treatment decisions."
    )


async def _enrich_from_databases(gene: str, cancer_type: str) -> tuple[int, list[dict]]:
    """Async helper: call COSMIC + cBioPortal in parallel for *gene*."""
    from services.cosmic import get_cosmic_mutations
    from services.cbioportal import get_gene_panel_data
    import asyncio

    cosmic_task = asyncio.create_task(get_cosmic_mutations(gene, cancer_type))
    cbioportal_task = asyncio.create_task(get_gene_panel_data(gene))

    cosmic_records, cbioportal_data = await asyncio.gather(cosmic_task, cbioportal_task)

    cosmic_count = sum(r.get("sample_count", 0) for r in cosmic_records)
    logger.info("[enrich] COSMIC: %d samples, cBioPortal: %d studies for %s",
                cosmic_count, len(cbioportal_data), gene)
    return cosmic_count, cbioportal_data


async def _call_llm_explainer(
    gene, has_target, cancer_type, mutations_summary, top_drug, cosmic_count
) -> str:
    """Async helper: call the LLM explainer service."""
    from services.llm_explainer import generate_plain_language_summary
    return await generate_plain_language_summary(
        gene=gene,
        has_target=has_target,
        cancer_type=cancer_type,
        mutations_summary=mutations_summary,
        top_drug=top_drug,
        cosmic_count=cosmic_count,
    )
