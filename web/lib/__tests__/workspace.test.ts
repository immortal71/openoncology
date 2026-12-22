import { describe, expect, it } from "vitest";
import { DEMO_REPURPOSING, DEMO_RESULTS } from "@/lib/demo-data";
import { OFF_LABEL_FIXTURE } from "@/lib/off-label-fixture";
import { buildCase, levelApplies, sourceRow, variantMeasurements } from "@/lib/workspace";

const demo = buildCase(DEMO_RESULTS, DEMO_REPURPOSING.candidates, { demo: true });
const withOffLabel = buildCase(DEMO_RESULTS, [...DEMO_REPURPOSING.candidates, OFF_LABEL_FIXTURE], { demo: true });

describe("buildCase", () => {
  it("keeps measured zero and identifiers on their recorded variant", () => {
    const [kras, tp53] = DEMO_RESULTS.mutations;
    const ws = buildCase({ ...DEMO_RESULTS, mutations: [
      { ...kras, vaf: 0, depth: 0, clinvar_id: "VCV000012345", cosmic_id: "COSM123" },
      { ...tp53, vaf: null },
    ] }, []);
    expect(variantMeasurements(ws.variants[0]).map(row => row.value)).toEqual(["0%", "0", "VCV000012345", "COSM123"]);
    expect(variantMeasurements(ws.variants[1])).toEqual([]);
    expect(ws.gaps.filter(g => g.item === "Read depth").map(g => g.scope)).toEqual([ws.variants[1].name]);
    expect(ws.gaps.some(g => g.item === "ClinVar review status")).toBe(true);
  });
  it("keeps every candidate, ranked by score, grouped by tier", () => {
    expect(withOffLabel.candidates.map((c) => c.name)).toEqual(["Sotorasib", "Adagrasib", "Osimertinib"]);
    expect(withOffLabel.candidates.map((c) => c.rank)).toEqual([1, 2, 3]);
    expect(withOffLabel.groups.map((g) => g.key)).toEqual(["fda_approved", "repurposed"]);
  });

  it("shows no drug in the demo case for a gene it does not carry", () => {
    expect(demo.candidates.map((c) => c.name)).toEqual(["Sotorasib", "Adagrasib"]);
  });

  it("uses the targetable variant as the lead", () => {
    expect(demo.lead?.name).toBe("KRAS G12C");
    expect(demo.title).toBe("KRAS G12C");
    expect(demo.tumorShort).toBe("NSCLC");
  });

  it("flags near-ties under 0.02", () => {
    expect(demo.nearTies).toEqual([{ name: "Adagrasib", above: "Sotorasib" }]);
  });

  it("hides pending-review and derived signals, and says which", () => {
    const top = demo.candidates[0];
    expect(top.sources).toEqual(["OncoKB", "OpenTargets assoc. 0.90"]);
    expect(top.hidden.map((h) => h.name)).toEqual(["DiffDock", "ClinicalPhase"]);
  });

  it("does not apply the lead's evidence level to a different-indication candidate", () => {
    const osimertinib = withOffLabel.candidates[2];
    expect(osimertinib.approval.differentIndication).toBe(true);
    expect(levelApplies(osimertinib, withOffLabel.lead)).toBe(false);
    expect(sourceRow("OncoKB", osimertinib, withOffLabel.lead).value).toBe("Listed");
    expect(sourceRow("OncoKB", demo.candidates[0], demo.lead).value).toBe("OncoKB Level 1 · KRAS G12C");
  });

  it("states gaps by kind without inventing values", () => {
    const states = new Set(demo.gaps.map((g) => g.state));
    expect(states.has("not_supplied")).toBe(true);
    expect(states.has("not_recorded")).toBe(true);
    expect(demo.gaps.some((g) => g.item === "AlphaMissense class" && g.scope === "KRAS G12C")).toBe(true);
    expect(demo.gaps.some((g) => g.state === "lookup_failed")).toBe(false);
  });

  it("reports a failed lookup as its own state", () => {
    const failed = buildCase({ ...DEMO_RESULTS, mutations: [{ gene: "KRAS", hgvs: "p.Gly12Cys", evidence_lookup_status: "unavailable" }] }, []);
    expect(failed.gaps.some((g) => g.state === "lookup_failed" && g.scope === "KRAS G12C")).toBe(true);
    expect(failed.candidates).toEqual([]);
  });
});
