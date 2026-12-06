import { DEMO_REPURPOSING, DEMO_RESULTS } from "@/lib/demo-data";
import { buildCase } from "@/lib/workspace";

export type FeaturedEvidence = {
  candidateId: string;
  variant: string;
  tumor: string;
  title: string;
  citation: string;
  href: string;
  trialId: string;
  finding: string;
  limitation: string;
};

export const featuredCase = buildCase(DEMO_RESULTS, DEMO_REPURPOSING.candidates, { demo: true });

export const FEATURED_EVIDENCE: Readonly<Record<string, FeaturedEvidence>> = {
  CHEMBL4535757: {
    candidateId: "CHEMBL4535757",
    variant: "KRAS G12C",
    tumor: "Non-small cell lung cancer",
    title: "CodeBreaK 100",
    citation: "Skoulidis et al., NEJM 2021 · PMID 34096690",
    href: "https://pubmed.ncbi.nlm.nih.gov/34096690/",
    trialId: "NCT03600883",
    finding: "In CodeBreaK 100, 46 of 124 evaluable participants (37.1%) with previously treated advanced KRAS G12C lung cancer had an objective response to sotorasib.",
    limitation: "Single-arm cohort. The example does not record stage or prior therapy, so individual applicability is unknown.",
  },
  CHEMBL4594350: {
    candidateId: "CHEMBL4594350",
    variant: "KRAS G12C",
    tumor: "Non-small cell lung cancer",
    title: "KRYSTAL-1",
    citation: "Jänne et al., NEJM 2022 · PMID 35658005",
    href: "https://pubmed.ncbi.nlm.nih.gov/35658005/",
    trialId: "NCT03785249",
    finding: "In KRYSTAL-1, 48 of 112 evaluable participants (42.9%) with KRAS G12C lung cancer had an objective response to adagrasib. The study enrolled people previously treated with platinum chemotherapy and PD-1 or PD-L1 therapy.",
    limitation: "Single-arm cohort. The example does not record prior therapy, so individual applicability is unknown.",
  },
};
