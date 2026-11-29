export type CaseAudit = {
  recommendation_state?: string | null;
  excluded_candidates?: { drug_name: string; atc_codes: string[]; reason: string }[];
  evidence_provenance?: {
    path?: string;
    is_current?: boolean;
    snapshot_date?: string | null;
    resolved_at?: string | null;
    age_days?: number | null;
    max_cache_age_days?: number | null;
    table_path?: string | null;
    caveat?: string;
    recommendations_withheld?: boolean;
    withheld_reason?: string | null;
  } | null;
  algorithm_version?: { version?: string; fingerprint?: string } | null;
};

const paths: Record<string, string> = {
  fresh_cache: "Fresh cached table",
  stale_cache: "Stale cached table",
  static_fallback: "Built-in static table",
  download: "Downloaded table",
  live_api: "Live API",
  not_recorded: "Not recorded",
};

const states: Record<string, string> = {
  no_mutations_detected: "No mutations were detected.",
  no_targetable_mutation: "No targetable mutation was identified.",
  no_approved_therapy_found: "No approved therapy was found in this analysis.",
};

export function EmptyRanking({ result }: { result: CaseAudit }) {
  const evidence = result.evidence_provenance;
  return (
    <section aria-labelledby="empty-ranking" className="border-t border-[#171717] py-4">
      <h2 id="empty-ranking" className="text-xl font-semibold">{evidence?.recommendations_withheld ? "Recommendations withheld" : "No ranked candidates"}</h2>
      <p className="mt-2 text-sm">{evidence?.recommendations_withheld
        ? evidence.withheld_reason || "The result records a decision to withhold recommendations. The reason was not saved."
        : states[result.recommendation_state ?? ""] ?? "The result contains no ranked candidates. The reason was not recorded."}</p>
    </section>
  );
}

export function Exclusions({ result }: { result: CaseAudit }) {
  const rows = result.excluded_candidates ?? [];
  if (!rows.length) return null;
  return (
    <details className="mt-4 border-y border-[#D8D8D8] text-[13px]">
      <summary className="cursor-pointer py-2 font-medium focus-visible:outline-2">View excluded candidates ({rows.length})</summary>
      <ul className="divide-y divide-[#E5E5E5]">
        {rows.map((row, i) => <li key={row.drug_name + i} className="py-3">
          <p className="font-semibold">{row.drug_name}</p>
          <p className="mt-1">{row.reason || "Reason not recorded"}</p>
          <p className="mt-1 text-xs text-[#525252]">ATC codes · {row.atc_codes?.join(", ") || "Not recorded"}</p>
        </li>)}
      </ul>
    </details>
  );
}

export function evidenceFreshness(result: CaseAudit) {
  const evidence = result.evidence_provenance;
  if (!evidence?.path || evidence.path === "not_recorded" || evidence.is_current == null) return "Not recorded";
  return evidence.is_current ? "Current at analysis" : "Not established as current";
}

export function provenanceFields(result: CaseAudit) {
  const evidence = result.evidence_provenance;
  const path = evidence?.path;
  const fields: [string, string][] = [
    ["Evidence source", paths[path ?? "not_recorded"] ?? path ?? "Not recorded"],
    ["Freshness at analysis", evidenceFreshness(result)],
    ["Snapshot date", evidence?.snapshot_date || "Not recorded"],
  ];
  if (evidence?.table_path) fields.push(["Backing table", paths[evidence.table_path] ?? evidence.table_path]);
  if (evidence?.resolved_at) fields.push(["Resolved at", evidence.resolved_at]);
  if (evidence?.age_days != null) fields.push(["Snapshot age at analysis", evidence.age_days + " days"]);
  if (evidence?.max_cache_age_days != null) fields.push(["Maximum cache age", evidence.max_cache_age_days + " days"]);
  fields.push(["Algorithm version", result.algorithm_version?.version || "Not recorded"]);
  if (result.algorithm_version?.fingerprint) fields.push(["Scoring fingerprint", result.algorithm_version.fingerprint]);
  return fields;
}

export function CaseProvenance({ result }: { result: CaseAudit }) {
  const evidence = result.evidence_provenance;
  const fields = provenanceFields(result);
  return (
    <section aria-labelledby="case-provenance" className="mt-6 border-t border-[#171717] pt-3">
      <h3 id="case-provenance" className="text-[16px] font-semibold">Case evidence provenance</h3>
      <p className="mt-1 text-xs text-[#525252]">Evidence and scoring rules recorded for the whole analysis.</p>
      <dl className="mt-2 divide-y divide-[#E5E5E5] text-[13px]">
        {fields.map(([name, value]) => <div key={name} className="grid grid-cols-2 gap-3 py-1.5">
          <dt className="text-[#525252]">{name}</dt><dd className="break-words">{value}</dd>
        </div>)}
      </dl>
      {evidence?.caveat && <p className="mt-2 text-[13px]">{evidence.caveat}</p>}
    </section>
  );
}

export const excludedExample: CaseAudit = {
  recommendation_state: "candidates_available",
  excluded_candidates: [{
    drug_name: "Example compound A",
    atc_codes: [],
    reason: "This synthetic candidate did not meet the oncology relevance filter.",
  }],
  evidence_provenance: { path: "fresh_cache", is_current: true, snapshot_date: "2026-11-15", age_days: 0 },
  algorithm_version: { version: "demo-v1" },
};
export const withheldExample: CaseAudit = {
  recommendation_state: "no_approved_therapy_found",
  evidence_provenance: {
    path: "static_fallback", is_current: false, recommendations_withheld: true,
    withheld_reason: "In this example, the evidence policy required a current source. Only the static table was available.",
  },
};
