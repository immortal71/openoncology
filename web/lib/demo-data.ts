/**
 * Demo data for ?demo=true mode on all pages.
 * Source: demo_output.json (KRAS G12C, Non-Small Cell Lung Cancer)
 */

export const DEMO_ID = "demo-nsclc-kras-g12c";

export const DEMO_RESULTS = {
  submission_id: DEMO_ID,
  status: "completed",
  cancer_type: "Non-Small Cell Lung Cancer",
  has_targetable_mutation: true,
  target_gene: "KRAS",
  summary:
    "Analysis identified 2 variant(s) in KRAS, TP53. Top repurposing candidate: Sotorasib (OncoKB Level 1). Cancer type: Non-Small Cell Lung Cancer.",
  plain_language_summary:
    "This tumor carries a KRAS G12C mutation — a well-characterized actionable driver in lung cancer. Sotorasib and Adagrasib are ranked as top candidates. Both have FDA accelerated approval for use after prior systemic therapy. Oncologist review is required before any treatment decision.",
  patient_summary: {
    explanation:
      "This tumor carries a KRAS G12C mutation. Two drugs that target this mutation have accelerated FDA approval for non-small cell lung cancer after prior systemic therapy.",
    top_drugs: [
      {
        drug_name: "Sotorasib (Lumakras)",
        approval_status: "FDA Approved — NSCLC KRAS G12C, accelerated approval, after prior systemic therapy",
        patient_note: "First FDA-approved drug specifically for KRAS G12C mutations in lung cancer.",
      },
      {
        drug_name: "Adagrasib (Krazati)",
        approval_status: "FDA Approved — NSCLC KRAS G12C, accelerated approval, after prior systemic therapy",
        patient_note: "A KRAS G12C inhibitor, also with accelerated FDA approval.",
      },
    ],
    what_next: [
      "Share this report with your oncologist or molecular tumor board",
      "Ask your oncologist whether a clinical trial fits; ClinicalTrials.gov lists open KRAS G12C studies",
      "Request full genomic profiling if only partial VCF available",
    ],
  },
  mutations: [
    {
      gene: "KRAS",
      hgvs: "p.Gly12Cys",
      classification: "Pathogenic",
      oncokb_level: "LEVEL_1",
      is_targetable: true,
    },
    {
      gene: "TP53",
      hgvs: "p.Arg175His",
      classification: "Pathogenic",
      oncokb_level: "",
      is_targetable: false,
    },
  ],
  cbioportal_data: null,
  cosmic_sample_count: null,
  result_id: DEMO_ID,
};

export const DEMO_REPURPOSING = {
  has_targetable_mutation: true,
  target_gene: "KRAS",
  candidates: [
    {
      drug_name: "Sotorasib",
      chembl_id: "CHEMBL4535757",
      approval_status: "FDA Approved",
      mechanism: "Covalent KRAS G12C inhibitor — locks the protein in inactive GDP-bound state",
      opentargets_score: 0.9,
      rank_score: 0.9827,
      evidence_sources: ["OncoKB", "OpenTargets", "DiffDock", "ClinicalPhase"],
      matched_terms: ["KRAS G12C", "NSCLC", "AMG-510"],
      // classify_drug_tier() output (api/ai/ranking.py:161) for a real
      // OncoKB Level 1 match — same field the live endpoint returns.
      drug_tier: "fda_approved",
    },
    {
      drug_name: "Adagrasib",
      chembl_id: "CHEMBL4594350",
      approval_status: "FDA Approved",
      mechanism: "Irreversible KRAS G12C inhibitor with CNS penetration",
      opentargets_score: 0.88,
      rank_score: 0.9731,
      evidence_sources: ["OncoKB", "OpenTargets", "DiffDock", "ClinicalPhase"],
      matched_terms: ["KRAS G12C", "NSCLC", "MRTX849"],
      drug_tier: "fda_approved",
    },
  ],
};
