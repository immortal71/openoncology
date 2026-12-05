const CLINVAR_BASE = "https://www.ncbi.nlm.nih.gov/clinvar";
const COSMIC_SEARCH = "https://cancer.sanger.ac.uk/cosmic/search?q=";

/**
 * Link for a stored ClinVar identifier. A bare number or a VCV accession is a
 * variation id, an RCV accession has its own record page, and anything else
 * falls back to a ClinVar search so an unexpected format still lands somewhere.
 */
export function clinvarUrl(id: string | null | undefined): string | null {
  const value = id?.trim();
  if (!value) return null;
  if (/^\d+$/.test(value)) return `${CLINVAR_BASE}/variation/${Number(value)}/`;
  const vcv = /^VCV0*(\d+)(?:\.\d+)?$/i.exec(value);
  if (vcv) return `${CLINVAR_BASE}/variation/${Number(vcv[1])}/`;
  const rcv = /^(RCV\d+)(?:\.\d+)?$/i.exec(value);
  if (rcv) return `${CLINVAR_BASE}/${rcv[1].toUpperCase()}/`;
  return `${CLINVAR_BASE}/?term=${encodeURIComponent(value)}`;
}

export function cosmicUrl(id: string | null | undefined): string | null {
  const value = id?.trim();
  return value ? `${COSMIC_SEARCH}${encodeURIComponent(value)}` : null;
}

/** Variant allele fraction (0–1) as a percentage. 0 is a value, not a gap. */
export function formatVaf(vaf: number | null | undefined): string | null {
  if (typeof vaf !== "number" || !Number.isFinite(vaf)) return null;
  return `${(vaf * 100).toFixed(1)}%`;
}

export function formatDepth(depth: number | null | undefined): string | null {
  if (typeof depth !== "number" || !Number.isFinite(depth)) return null;
  return `${depth.toLocaleString("en-US")} reads`;
}
