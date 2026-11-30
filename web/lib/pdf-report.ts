import { jsPDF } from "jspdf";
import type { FeaturedEvidence } from "@/lib/featured-case";
import type { QCPresentation } from "@/lib/sample-qc";
import { matchedVariants, variantMeasurements, GAP_LABELS, type GapState, NEAR_TIE, type WsCandidate, type WsCase } from "@/lib/workspace";

const MARGIN = 48;
const WIDTH = 595.28 - MARGIN * 2; // A4 width in points, minus margins

/** Builds and downloads a PDF from the exact same fields the on-screen detail panel
    shows for this candidate — no content here that isn't already rendered in the UI. */
export function downloadCaseReport(ws: WsCase, c: WsCandidate, labReport = false, report?: {
  matchedTerms: string[];
  aliases: string[];
  literature?: FeaturedEvidence;
  handoff?: { qc: QCPresentation; provenance: [string, string][]; caveat?: string };
  limits: { title: string; items: { item: string; state: GapState; note: string }[] }[];
}) {
  const doc = new jsPDF({ unit: "pt", format: "a4" });
  let y = MARGIN;

  const line = (text: string, size: number, opts: { bold?: boolean; color?: [number, number, number]; gap?: number; href?: string } = {}) => {
    doc.setFont("helvetica", opts.bold ? "bold" : "normal");
    doc.setFontSize(size);
    doc.setTextColor(...(opts.color ?? [36, 33, 43]));
    const wrapped = doc.splitTextToSize(labReport ? text.replace(/[–—]/g, "-") : text, WIDTH);
    for (const row of wrapped) {
      if (y > 780) {
        doc.addPage();
        y = MARGIN;
      }
      if (opts.href) doc.textWithLink(row, MARGIN, y, { url: opts.href });
      else doc.text(row, MARGIN, y);
      y += size * 1.35;
    }
    y += opts.gap ?? 6;
  };

  const section = (title: string, body: string) => {
    line(title.toUpperCase(), 10, { bold: true, color: [98, 94, 104], gap: 3 });
    line(body, 11, { gap: 14 });
  };

  line(`${ws.title} · ${ws.tumor}`, 18, { bold: true, gap: 2 });
  line("Evidence review", 11, { color: [98, 94, 104], gap: 14 });

  if (ws.demo) line("Demo case · not a real patient", 10, { color: [158, 74, 58], gap: 2 });
  line("Research prototype, not a medical device. Every result needs oncologist review.", 9.5, { color: [98, 94, 104], gap: 18 });

  line(`Selected candidate: ${c.name}`, 15, { bold: true, gap: 2 });
  const review = `Oncologist review: ${ws.reviewed === null ? "Not recorded" : ws.reviewed ? "Reviewed" : "Pending"}`;
  line(labReport ? review : `${ws.title} · ${ws.tumor}`, 10.5, { color: [98, 94, 104], gap: 10 });
  const handoff = report?.handoff;
  if (handoff) {
    line("Case reference: " + ws.id, 10, { bold: true });
    line(handoff.qc.label, 11, { bold: true });
    for (const warning of handoff.qc.warnings) line(warning, 10);
  }

  line(`Score ${c.score !== null ? c.score.toFixed(2) : "—"}   ·   Rank ${c.rank} of ${ws.candidates.length}`, 11, { bold: true, gap: 4 });
  const tie = ws.nearTies.find((t) => t.name === c.name || t.above === c.name);
  let rankingNote = "Ranks candidates within this case. It is not a response probability.";
  if (tie) rankingNote += ` ${tie.name} scores within ${NEAR_TIE} of ${tie.above}: treat the pair as a near-tie.`;
  if (tie && labReport) rankingNote += " Why the scores differ: Not recorded.";
  line(rankingNote, 9.5, { color: [98, 94, 104], gap: 16 });

  section("Why it appears", [c.tierInfo.heading, ...(report?.matchedTerms ?? c.matched)].join(" · "));
  if (labReport) {
    const variants = matchedVariants(ws, c);
    section("Variant evidence", variants.length ? variants.map(v => `${v.name} · ${v.level?.label ?? "Level not recorded"}`).join(", ") : "No variant-specific level linked to this candidate.");
    for (const variant of variants) {
      const rows = variantMeasurements(variant);
      if (rows.length) {
        line("Sequencing details for " + variant.name, 10, { bold: true });
        for (const row of rows) line(row.label + ": " + row.value, 10, { href: row.href });
      }
    }
  } else if (ws.lead?.level) section("Variant evidence", `${ws.lead.name} · ${ws.lead.level.label}. Candidate-specific evidence record not stored.`);

  const approvalNote = c.approval.qualifier ? `indication: ${c.approval.qualifier}` : c.summaryIndication ? `${c.summaryIndication} (case summary)` : "indication not stored in this result";
  section("Approval", `${c.approval.label}, as reported · ${approvalNote}`);

  if (!report) section("Side effects", "Not supplied in this result.");

  section("Sources", `${c.sources.length ? c.sources.join(", ") : "No provider listed for this candidate"}. Exact lookup record not stored in this result.`);

  const literature = report?.literature;
  if (labReport && ws.demo && literature?.candidateId === c.id && matchedVariants(ws, c).some(variant => variant.name === literature.variant)) {
    if (y > 630) {
      doc.addPage();
      y = MARGIN;
      line(ws.title + " · " + c.name, 16, { bold: true });
    }
    line("PUBLIC CLINICAL EVIDENCE", 10, { bold: true, color: [98, 94, 104], gap: 3 });
    line("Curated for this demo independently of the ranking. This study did not generate the displayed scores.", 10);
    line(literature.title + " · " + literature.citation, 11, { bold: true, href: literature.href, gap: 2 });
    const trialUrl = "https://clinicaltrials.gov/study/" + literature.trialId;
    line("ClinicalTrials.gov · " + literature.trialId, 10, { href: trialUrl });
    line(literature.finding, 11);
    line(literature.limitation, 10, { gap: 14 });
  }

  section("Mechanism", c.mechanism ?? "Not reported");

  const identifiers = [...(report?.aliases ?? []), c.chembl].filter(Boolean);
  if (identifiers.length) section("Identifiers", identifiers.join(" · "));

  if (report) {
    doc.addPage();
    y = MARGIN;
    line(ws.title + " · " + c.name, 16, { bold: true });
    line("Evidence limits", 13, { bold: true });
    for (const group of report.limits) {
      if (!group.items.length) continue;
      line(group.title, 11, { bold: true, gap: 2 });
      for (const gap of group.items) {
        line(gap.item + " · " + GAP_LABELS[gap.state] + ". " + gap.note, 10);
      }
    }
  }

  if (!labReport) line(review, 10.5, { bold: true, gap: 2 });
  if (handoff) {
    section("Evidence at analysis", handoff.provenance.map(([label, value]) => label + ": " + value).join("\n"));
    if (handoff.caveat) line(handoff.caveat, 10);
  }
  line(`Generated ${new Date().toLocaleString()} from the on-screen result. Not a stored clinical document.`, 8.5, { color: [143, 137, 153], gap: 0 });

  const safeTitle = ws.title.replace(/[^a-z0-9]+/gi, "-").toLowerCase();
  const safeDrug = c.name.toLowerCase().replace(/[^a-z0-9-]+/g, "-");
  const reference = handoff ? ws.id.replace(/[^a-z0-9-]+/gi, "-") + "-" : "";
  if (handoff) {
    const pages = doc.getNumberOfPages();
    for (let page = 1; page <= pages; page++) {
      doc.setPage(page);
      doc.setFont("helvetica", "normal");
      doc.setFontSize(8);
      doc.setTextColor(75, 75, 75);
      doc.text(ws.id + "  |  " + c.name, MARGIN, 815, { maxWidth: WIDTH - 50 });
      doc.text(page + "/" + pages, 595.28 - MARGIN, 815, { align: "right" });
    }
  }
  doc.save(`${reference}${safeTitle}-${safeDrug}-evidence-review.pdf`);
}
