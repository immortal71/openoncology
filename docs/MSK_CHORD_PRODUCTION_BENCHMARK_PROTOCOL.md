# Replacement MSK-CHORD production benchmark protocol

**Status:** Proposed evaluation design. No replacement result has been run or approved.
**Scope:** Retrospective research evaluation; no treatment recommendation claim.

## Why a replacement is needed

The saved MSK-CHORD experiment is an evidence-lookup concordance study, as [the benchmark reference](BENCHMARK.md#msk-chord-evidence-lookup-benchmark) now states. In `scripts/mskchord/run_openoncology_on_mskchord.py`, `_qualifying_alterations()` reads `targeted_drugs` to choose the alteration handed to lookup. `_rank_for_variant()` sorts lookup drugs by evidence level and insertion order; it does not call `api/ai/ranking.py::rank_candidates()`. Its 83.6% exact top-three figure therefore cannot measure whole-profile selection or the production composite ranker. Preserve the saved run and its numbers as a historical artifact.

MSK-CHORD's extracted mutations, CNAs and fusions are not raw VCF files. Replaying those records through the ranking engine and testing VCF ingestion are **two separate evaluations**. Neither substitutes for prospective clinical validation.

## Lock the protocol before scoring

1. Freeze the cohort export, reference-treatment mapping, evidence snapshots, ranking configuration, code commit and normalization rules. Record their hashes and dates in a manifest. Keep live network calls disabled during scored runs; missing evidence is an explicit result, never a silent change of source.
2. Enumerate every patient before ranking. Report the flow from all extracted patients through eligibility, unsupported alteration classes, missing fields, errors and abstentions. The existing 5,190 / 2,505 / 2,466 counts describe the old experiment; establish new denominators from the frozen protocol.
3. Partition patients by a stable hash of patient ID into development and locked evaluation sets. Freeze rules and candidate generation before looking at locked-set labels. Do not tune weights, evidence ordering, candidate filters or thresholds on the locked set. If the existing CHORD cohort influenced current rules, call the first production-path run a retrospective audit, not independent validation; obtain an independent cohort for a genuinely held-out estimate.
4. Pre-register outcomes, exclusions, error handling and comparison baselines. Keep every attempted case in the output, including no prediction.

## Separate prediction from the answer key

The prediction stage receives only a `RankingCase` with patient ID, cancer type, all available mutations, CNAs and fusions, and documented quality/context fields. It must not receive `targeted_drugs`, treatment dates, outcomes, `targeted_match` verdicts or any field derived from them. Use an allowlist to construct this object from the cohort, then test that changing or deleting reference-treatment fields cannot change its serialized bytes or predictions.

Run the application candidate-generation, indication and resistance handling, and `rank_candidates()` with a frozen configuration. If a production stage cannot consume an alteration class or requires a field absent from CHORD, record `unsupported` or `missing_input`; do not synthesize a favorable variant or quietly skip the patient. Persist one immutable prediction record per eligible patient: input hash, evidence/config versions, recommendation state, ordered drug IDs and scores, excluded candidates with reasons, error or abstention reason, and runtime metadata. No treatment label belongs in this record.

Only after the prediction file and its hash are frozen may the scorer join the separately stored answer key. A second process or module should perform this join. A test must fail if ranking-stage imports or inputs expose the label file. Human reviewers inspect the allowlist and the frozen manifest before unlocking the evaluation split.

## Outcomes and reporting

Report exact received-drug Hit@1 and Hit@3, same-class concordance with a frozen class map, no-valid-recommendation rate, unsupported or clinically inappropriate high-ranked candidates where independently assessable, coverage by alteration and cancer type, and all errors and abstentions. Give both all-eligible and prediction-only denominators. Use patient-level confidence intervals and case-level failure analysis. Reference-drug agreement measures retrospective prescribing concordance; it is not clinical efficacy, oncologist agreement or prospective safety.

Compare against a non-leaking evidence-level baseline that receives the same label-blind case and candidate pool. Document every difference between baseline and full engine. Do not attribute a lift to one evidence source unless the baseline differs by that source alone and both outputs are reproducible from frozen inputs.

## Independent VCF-path evaluation

The CHORD replay cannot test VCF parsing. The separate [OO-42 plan](../BACKLOG.md) should run verified, build-consistent VCF fixtures through parsing, annotation, worker, candidate generation and ranking, with network services mocked at the HTTP boundary. Compare its top-three and recommendation state with the direct path for the same synthetic cases. Keep coding-only notation, absent `GENE`, multiallelic and non-PASS records visible as separate outcomes. This path must detect failures that a direct protein-notation benchmark cannot see.

## Acceptance before a new accuracy claim

- A reviewer signs off on cohort eligibility, reference-label independence, supported alteration classes and a frozen evaluation manifest.
- The production-path run calls the real ranking function, receives every available alteration without a treatment-conditioned selection step, and records all attempted patients.
- Repeated offline runs produce byte-identical prediction and metric files. The CI subset rejects label leakage, changes in cohort membership, nondeterministic ordering and unexpected network access.
- The existing hard clinical gate still passes at its locked thresholds; any changed case is reported, never absorbed by lowering a threshold.
- A clinician reviews every high-confidence inappropriate recommendation and the sampled failure cases before public claims change. Clinical use requires separate validation and operational clearance.

The implementation belongs to the protected scientific paths listed in `AGENTS.md` and [BACKLOG OO-29 and OO-42](../BACKLOG.md). This document approves no metric or ranking change by itself.
