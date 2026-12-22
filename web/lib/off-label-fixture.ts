/**
 * Invented off-label row for unit tests and /lab wireframes only. It is NOT part of the demo case:
 * the KRAS G12C case has no EGFR alteration, so an EGFR drug must not be shown for it.
 */
export const OFF_LABEL_FIXTURE = {
  drug_name: "Osimertinib",
  chembl_id: "CHEMBL3353410",
  approval_status: "FDA Approved — different indication (EGFR)",
  mechanism: "EGFR T790M inhibitor — included as combination therapy candidate",
  opentargets_score: 0.61,
  rank_score: 0.71,
  evidence_sources: ["OncoKB", "ClinVar"],
  matched_terms: ["EGFR", "NSCLC", "combination"],
  drug_tier: "repurposed",
};
