"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { FEATURED_EVIDENCE, featuredCase } from "@/lib/featured-case";
import { downloadCaseReport } from "@/lib/pdf-report";
import { VariantMeasurements } from "@/components/workspace/variant-measurements";
import { presentSampleQC, TONE_CLASSES, type SampleQC } from "@/lib/sample-qc";
import { DEMO_REPURPOSING, DEMO_RESULTS } from "@/lib/demo-data";
import { OFF_LABEL_FIXTURE } from "@/lib/off-label-fixture";
import { buildCase, GAP_LABELS, matchedVariants as matchesFor, sourceRow, type GapState, type WsCandidate, type WsCase } from "@/lib/workspace";

import { CaseProvenance, EmptyRanking, Exclusions, evidenceFreshness, excludedExample, withheldExample, provenanceFields, type CaseAudit } from "./case-audit";

type Scenario = "initial" | "compare" | "sources" | "sparse" | "zero" | "excluded" | "withheld" | "empty";
type Item = { item: string; state: GapState; note: string };

const SCENARIOS: { key: Scenario; label: string }[] = [
  { key: "initial", label: "1 · Initial view" },
  { key: "compare", label: "2 · Comparison open" },
  { key: "sources", label: "3 · Source inspection" },
  { key: "sparse", label: "4 · Missing score" },
  { key: "zero", label: "5 · Zero score" },
  { key: "excluded", label: "6 · Exclusions" },
  { key: "withheld", label: "7 · Withheld" },
  { key: "empty", label: "8 · No candidates" },
];

const DEMO = buildCase(DEMO_RESULTS, DEMO_REPURPOSING.candidates, { demo: true });
const sparse = { ...OFF_LABEL_FIXTURE, evidence_sources: [], opentargets_score: undefined };
const SPARSE = buildCase(DEMO_RESULTS, [{ ...sparse, rank_score: undefined }], { demo: true });
const ZERO = buildCase(DEMO_RESULTS, [{ ...sparse, rank_score: 0 }], { demo: true });
const EMPTY = buildCase(DEMO_RESULTS, [], { demo: true });
const fixture = (s: Scenario) => s === "sparse" ? SPARSE : s === "zero" ? ZERO : s === "withheld" || s === "empty" ? EMPTY : DEMO;
const WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
const RANKING_NOTE = "Scores rank candidates within this case. They are not response probabilities.";

const muted = "text-[#525252]";
const rule = "border-[#E5E5E5]";
const focusRing = "outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-dashed focus-visible:outline-[#525252]";
const button = `inline-flex min-h-9 items-center gap-1.5 rounded-[3px] border border-[#A3A3A3] bg-white px-3 text-[13px] font-medium text-[#171717] hover:bg-[#F5F5F5] ${focusRing}`;
const small = "text-[12px] leading-[18px]";

const word = (n: number) => WORDS[n] ?? String(n);
const later = (fn: () => void) => requestAnimationFrame(() => requestAnimationFrame(fn));
const provider = (s: string) => (s.startsWith("OpenTargets") ? "OpenTargets" : s);
const score = (c: WsCandidate) => (c.score === null ? "–" : c.score.toFixed(2));
const reviewLabel = (ws: WsCase) => (ws.reviewed === null ? "Not recorded" : ws.reviewed ? "Reviewed" : "Pending");
const analysisLabel = (ws: WsCase) => (!ws.status ? "Not recorded" : /^complete(d)?$/i.test(ws.status) ? "Complete" : ws.status);

function peersFor(ws: WsCase, c: WsCandidate): WsCandidate[] {
  const names = ws.nearTies.flatMap((t) => (t.name === c.name ? [t.above] : t.above === c.name ? [t.name] : []));
  return ws.candidates.filter((x) => x.id !== c.id && names.includes(x.name));
}

function inTie(ws: WsCase, c: WsCandidate) {
  return ws.nearTies.some((t) => t.name === c.name || t.above === c.name);
}

function candidateItems(c: WsCandidate): Item[] {
  const items: Item[] = [];
  if (!c.approval.qualifier && !c.summaryIndication) items.push({ item: "Indication", state: "not_recorded", note: "indication not stored in this result" });
  if (!c.sources.length) items.push({ item: "Sources", state: "not_recorded", note: "No provider was recorded for this candidate." });
  items.push({ item: "Per-rule score breakdown", state: "not_recorded", note: "Only the final case score is saved" });
  if (c.hidden.length) items.push({ item: "Other scoring inputs", state: "not_recorded", note: `${c.hidden.map((h) => h.name).join(", ")}: names only, values not in this result` });
  if (!c.mechanism) items.push({ item: "Mechanism", state: "not_supplied", note: "Mechanism not reported" });
  items.push({ item: "Side effects", state: "not_supplied", note: "Not supplied in this result" });
  return items;
}

function Token({ children, strong }: { children: ReactNode; strong?: boolean }) {
  return <span className={`inline-flex h-6 shrink-0 items-center whitespace-nowrap rounded-[3px] border px-2 text-[12px] leading-none ${strong ? "border-[#525252] text-[#171717]" : "border-[#A3A3A3] text-[#525252]"}`}>{children}</span>;
}

function StateTag({ state }: { state: GapState }) {
  return <span className="inline-block w-[104px] shrink-0 whitespace-nowrap text-[11px] font-medium uppercase tracking-[0.02em] text-[#525252]">{GAP_LABELS[state]}</span>;
}

function GapList({ items }: { items: Item[] }) {
  return (
    <ul className={`divide-y divide-[#E5E5E5] border-t ${rule}`}>
      {items.map((g) => (
        <li key={`${g.item}-${g.note}`} className="flex gap-2 py-2 text-[13px] leading-[19px]">
          <StateTag state={g.state} />
          <span className="min-w-0">
            <span className="block text-[#171717]">{g.item}</span>
            <span className={`block ${small} ${muted}`}>{g.note}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function External({ href, children, note }: { href: string; children: ReactNode; note: string }) {
  return (
    <span className="block">
      <a href={href} target="_blank" rel="noreferrer" className={`text-[13px] text-[#171717] underline decoration-[#A3A3A3] underline-offset-2 ${focusRing}`}>
        {children} <span aria-hidden="true">↗</span>
        <span className="sr-only">(opens in a new tab)</span>
      </a>
      <span className={`block ${small} ${muted}`}>{note}</span>
    </span>
  );
}

function sourceRows(ws: WsCase, c: WsCandidate) {
  return c.sources.map((s) => {
    const base = sourceRow(s, c, null);
    const match = matchesFor(ws, c)[0] ?? null;
    const link = sourceRow(s, c, match).lookup;
    const note = base.name === "OncoKB" ? `Starts a new search for ${match?.name ?? "this gene"}; not the record used` : base.name === "OpenTargets" ? `Today's drug page, not the record behind ${base.value}` : "";
    return { ...base, link: link && base.name === "OpenTargets" ? { ...link, label: "Open OpenTargets drug page" } : link, note };
  });
}

export function ConceptA({ initialScenario, initialCandidate }: { initialScenario?: string; initialCandidate?: string }) {
  const [scenario, setScenario] = useState<Scenario>(SCENARIOS.find(item => item.key === initialScenario)?.key ?? "initial");
  const [preferred, setPreferred] = useState(initialCandidate);
  const ws = fixture(scenario);
  const audit: CaseAudit = scenario === "excluded" ? excludedExample : scenario === "withheld" ? withheldExample
    : scenario === "empty" ? { recommendation_state: "no_approved_therapy_found" } : {};
  const pickScenario = (s: Scenario) => {
    setPreferred(undefined);
    setScenario(s);
    const q = new URLSearchParams({ scenario: s });
    window.history.replaceState(window.history.state, "", window.location.pathname + "?" + q);
    window.scrollTo({top: 0});
  };
  return <>
      <div className="flex flex-wrap items-center gap-3 py-2 border-b border-[#A3A3A3] bg-[#F5F5F5] px-6">
        <p className="text-[13px] font-semibold">A · Phase 2</p>
        <div role="group" aria-label="Scenario" className="flex flex-wrap gap-1">
          {SCENARIOS.map((s) => (
            <button key={s.key} type="button" aria-pressed={scenario === s.key} onClick={() => pickScenario(s.key)} className={`h-8 rounded-[3px] border px-2.5 text-[12.5px] ${focusRing} ${scenario === s.key ? "border-[#171717] bg-white font-semibold" : "border-[#E5E5E5] bg-[#F5F5F5] text-[#525252] hover:bg-white"}`}>
              {s.label}
            </button>
          ))}
        </div>
        <a href="/lab/ws-a" className="ml-auto text-xs underline">Original A</a>
      </div>
      {ws.candidates.length === 0 ? (
        <article className="mx-auto max-w-4xl px-6 py-6">
          <p className="mb-3 text-sm">{ws.title} · {ws.tumor} · Demo case</p>
          <EmptyRanking result={audit} />
          <Exclusions result={audit} />
          <CaseProvenance result={audit} />
        </article>
      ) : <PopulatedReport key={scenario} ws={ws} audit={audit} scenario={scenario} preferred={preferred} />}
    </>;
}

type ReportProps = { ws: WsCase; audit: CaseAudit; sampleQC?: SampleQC | null; preferred?: string; initialView?: string };

function CaseIdentity({ ws, sampleQC }: Pick<ReportProps, "ws" | "sampleQC">) {
  const qc = presentSampleQC(sampleQC);
  return <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
    <span className="break-all">Case reference · <span className="font-mono">{ws.id}</span></span>
    {ws.demo
      ? <span>{qc.label}</span>
      : <a href="#sample-quality" className={`rounded border px-2 py-1 underline underline-offset-2 ${TONE_CLASSES[qc.tone]}`}>{qc.label}</a>}
  </div>;
}

export function PublicCaseReport(props: ReportProps) {
  const { ws, audit } = props;
  return <main className="font-[family-name:var(--font-atlas)]">
    <nav aria-label="Report navigation" className="flex items-center gap-4 border-b border-[#E5E5E5] px-4 py-3 text-sm sm:px-6">
      <a href={ws.demo ? "/atlas" : "/submit"} className="font-semibold">← {ws.demo ? "OpenOncology home" : "Submit a case"}</a>
      <a href="https://github.com/immortal71/openoncology/blob/main/docs/METHODS.md" target="_blank" rel="noreferrer" className="underline">Methods</a>
    </nav>
    {ws.candidates.length > 0 && !audit.evidence_provenance?.recommendations_withheld
      ? <PopulatedReport {...props} />
      : <article className="mx-auto max-w-4xl px-6 py-6">
          <h1 className="mb-3 text-xl font-semibold">{ws.title} · {ws.tumor}</h1>
          <CaseIdentity ws={ws} sampleQC={props.sampleQC} />
          <EmptyRanking result={audit} /><Exclusions result={audit} />
          <CaseProvenance result={audit} />
        </article>}
  </main>;
}

function PopulatedReport({ ws, audit, sampleQC, scenario, preferred, initialView }: ReportProps & { scenario?: Scenario }) {
  const first = ws.candidates.find(candidate => candidate.id === preferred) ?? ws.candidates[0];
  const [activeId, setActiveId] = useState(first.id);
  const [focusIdx, setFocusIdx] = useState(ws.groups.flatMap(group => group.items).findIndex(candidate => candidate.id === first.id));
  const [compareOpen, setCompareOpen] = useState(scenario === "compare");
  const [view, setView] = useState<"report" | "sources">(scenario === "sources" || initialView === "sources" ? "sources" : "report");
  const [announce, setAnnounce] = useState("");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const compareTrigger = useRef<HTMLButtonElement>(null);
  const compareHeading = useRef<HTMLHeadingElement>(null);
  const sourcesTrigger = useRef<HTMLButtonElement>(null);
  const sourcesHeading = useRef<HTMLHeadingElement>(null);
  const limitsRef = useRef<HTMLDetailsElement>(null);
  const options = useRef<(HTMLLIElement | null)[]>([]);
  const savedScroll = useRef<number | null>(null);


  const current = ws.candidates.find((c) => c.id === activeId) ?? ws.candidates[0];
  const total = ws.candidates.length;
  const matches = matchesFor(ws, current);
  const aliases = current.matched.filter(term => /^(AMG-510|MRTX849|AZD9291)$/i.test(term));
  const matchedTerms = current.matched.filter(term => !aliases.includes(term));
  const study = ws.demo && ws.id === featuredCase.id ? FEATURED_EVIDENCE[current.id] : undefined;
  const literature = study && matches.some(v => v.name === study.variant) && ws.tumor.toLowerCase() === study.tumor.toLowerCase() ? study : undefined;
  const peers = peersFor(ws, current);
  const peer = peers[0] ?? null;
  const caseGaps = ws.gaps.filter((g) => g.scope === null);
  const variantLimits = ws.variants.map(v => ({
    variant: v,
    matched: matches.some(match => match.key === v.key),
    gaps: ws.gaps.filter(gap => gap.scope === v.name),
  }));
  const rows = sourceRows(ws, current);
  const items = candidateItems(current);
  const flat = ws.groups.flatMap((g) => g.items);
  const caseProviders = Array.from(new Set(ws.candidates.flatMap((c) => c.sources.map(provider))));

  useEffect(() => {
    if (initialView === "variants") document.getElementById("wa-variants")?.scrollIntoView();
    if (initialView === "gaps" && limitsRef.current) {
      limitsRef.current.open = true;
      limitsRef.current.scrollIntoView();
    }
  }, [initialView]);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    if (!scenario) q.delete("scenario");
    if (scenario) q.set("scenario", scenario);
    else if (view === "sources") q.set("view", "sources");
    else if (q.get("view") === "sources") q.set("view", "candidates");
    q.set("candidate", current.id);
    window.history.replaceState(window.history.state, "", `${window.location.pathname}?${q.toString()}`);
  }, [scenario, current.id, view]);

  const select = (c: WsCandidate) => {
    setActiveId(c.id);
    const index = flat.findIndex(option => option.id === c.id);
    setFocusIdx(index);
    setAnnounce(`${c.name}, rank ${c.rank} of ${total}`);
    if (window.matchMedia("(min-width: 1024px)").matches) {
      options.current[index]?.focus({ preventScroll: true });
    } else {
      later(() => (view === "sources" ? sourcesHeading : headingRef).current?.focus());
    }
  };

  const onListKey = (e: KeyboardEvent<HTMLUListElement>) => {
    const last = flat.length - 1;
    let next = focusIdx;
    if (e.key === "ArrowDown") next = Math.min(last, focusIdx + 1);
    else if (e.key === "ArrowUp") next = Math.max(0, focusIdx - 1);
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      select(flat[focusIdx]);
      return;
    } else return;
    e.preventDefault();
    setFocusIdx(next);
    options.current[next]?.focus();
  };

  const openCompare = () => {
    setCompareOpen(true);
    later(() => compareHeading.current?.focus());
  };
  const closeCompare = () => {
    setCompareOpen(false);
    later(() => compareTrigger.current?.focus());
  };
  const openSources = () => {
    savedScroll.current = window.scrollY;
    setView("sources");
    later(() => sourcesHeading.current?.focus());
  };
  const backFromSources = () => {
    setView("report");
    later(() => {
      if (savedScroll.current === null) {
        headingRef.current?.focus();
        return;
      }
      window.scrollTo({ top: savedScroll.current });
      sourcesTrigger.current?.focus({ preventScroll: true });
      savedScroll.current = null;
    });
  };
  const comparison = peer ? [
    { field: "Case score", values: [score(current), score(peer)] },
    { field: "OpenTargets association", values: [current, peer].map(c => c.sources.some(s => provider(s) === "OpenTargets") && c.opentargets !== null ? c.opentargets.toFixed(2) : null) },
    { field: "Indication in ranked record", values: [current.approval.qualifier, peer.approval.qualifier] },
    { field: "Saved citation", values: [null, null] },
    { field: "Approval", values: [current.approval.label, peer.approval.label] },
    { field: "Matched variant", values: [current, peer].map(c => matchesFor(ws, c).map(v => v.name).join(", ") || null) },
  ].map(row => ({ ...row, group: row.values.every(value => value == null) ? "Not recorded for either" : row.values[0] === row.values[1] ? "Same for both" : "Recorded differences" })) : [];
  const headingBlock = (
    <div className="flex items-start justify-between gap-6 border-l-2 border-[#171717] bg-white pl-4">
      <div className="min-w-0">
        <p className={`${small} ${muted}`}>
          <span className="font-mono tabular-nums text-[#171717]">{current.rank}</span> of {total} in this case · {current.tierInfo.heading} · score{" "}
          <span className="font-mono tabular-nums text-[#171717]">{score(current)}</span>
        </p>
        <h2 ref={headingRef} tabIndex={-1} id="wa-report" className="scroll-mt-48 mt-0.5 text-[30px] font-semibold leading-[36px] tracking-[-0.03em] text-[#171717] outline-none focus-visible:underline focus-visible:decoration-2 focus-visible:underline-offset-4">
          {current.name}
        </h2>
        <p className="mt-0.5 text-[14px] leading-[20px]">
          <span className={muted}>{matches.length ? "Matched variant" : "Case context"} </span>
          <span className="font-medium text-[#171717]">{matches.map((v) => v.name).join(", ") || ws.title}</span>
          <span className={muted}> · {ws.tumor}</span>
        </p>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-white text-[#171717]" onKeyDown={event => {
      if (event.key !== "Escape") return;
      if (view === "sources") backFromSources();
      else if (compareOpen && peer) closeCompare();
    }}>
      <header className={`sticky ${scenario ? "top-16" : "top-0"} z-20 border-b border-[#A3A3A3] bg-white`}>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2 sm:px-6">
          <h1 className="text-[15px] font-semibold">{ws.title}</h1>
          <span className={muted}>{ws.tumor}</span>
          {ws.demo && <Token>Example case</Token>}
          <Token>Analysis · {analysisLabel(ws)}</Token>
          <Token strong>Oncologist review · {reviewLabel(ws)}</Token>
          {!scenario && <CaseIdentity ws={ws} sampleQC={sampleQC} />}
          {!scenario && !ws.demo && <span className="text-xs">Evidence freshness · {evidenceFreshness(audit)}</span>}
          <div className="flex flex-wrap items-center gap-3 sm:ml-auto">
            <button type="button" className={button} onClick={() => downloadCaseReport(ws, current, true, {
              matchedTerms,
              aliases,
              literature,
              handoff: scenario ? undefined : {
                qc: presentSampleQC(sampleQC),
                provenance: provenanceFields(audit),
                caveat: audit.evidence_provenance?.caveat,
              },
              limits: [
                { title: "For " + current.name, items },
                ...variantLimits.map(({ variant, matched, gaps }) => ({
                  title: "For " + variant.name + (matched ? " (matched variant)" : " (case context only)"),
                  items: gaps,
                })),
                { title: "Across this case", items: caseGaps },
              ],
            })}>Export {current.name} PDF</button>
            <a href="#wa-gaps" className="text-xs underline" onClick={event => {
              event.preventDefault();
              setView("report");
              later(() => {
                if (limitsRef.current) limitsRef.current.open = true;
                const heading = document.getElementById("wa-gaps");
                heading?.scrollIntoView();
                heading?.focus({ preventScroll: true });
              });
            }}>Evidence limits</a>
          </div>
        </div>
      </header>

      <a href="#wa-report" onClick={(e) => { e.preventDefault(); headingRef.current?.focus(); }} className="sr-only focus:not-sr-only focus:absolute focus:left-6 focus:z-30 focus:bg-white focus:px-3 focus:py-2 focus:text-[13px] focus:outline focus:outline-2 focus:outline-[#171717]">
        Skip to {current.name} report
      </a>

      <div className="grid gap-6 px-4 sm:px-6 lg:grid-cols-[minmax(200px,24%)_minmax(0,1fr)] pt-4 pb-24">
        <nav aria-label="Ranked candidates" className="self-start lg:sticky lg:top-36">
          <div className={`flex items-baseline justify-between border-b border-[#171717] pb-1.5 ${small}`}>
            <span className="font-semibold text-[#171717]">Ranked candidates</span>
            <span className={muted}>Case score</span>
          </div>
          <ul role="listbox" aria-label="Ranked candidates" onKeyDown={onListKey}>
            {ws.groups.map((g) => (
              <li key={g.key} role="presentation">
                <p className={`border-b ${rule} pt-3 pb-1 ${small} ${muted}`}>{g.heading}</p>
                <ul role="presentation">
                  {g.items.map((c) => {
                    const idx = flat.findIndex((x) => x.id === c.id);
                    const selected = c.id === current.id;
                    return (
                      <li
                        key={c.id}
                        ref={(el) => { options.current[idx] = el; }}
                        role="option"
                        aria-selected={selected}
                        tabIndex={idx === focusIdx ? 0 : -1}
                        onClick={() => select(c)}
                        onFocus={() => setFocusIdx(idx)}
                        className={`flex h-10 cursor-pointer items-center gap-3 border-b ${rule} pr-2 text-[13.5px] ${focusRing} ${selected ? "border-l-2 border-l-[#171717] bg-[#F5F5F5] pl-2.5 font-semibold" : "pl-3 hover:bg-[#F5F5F5]"}`}
                      >
                        <span className="w-4 font-mono text-[12px] tabular-nums text-[#525252]">{c.rank}</span>
                        <span className="min-w-0 flex-1 truncate">{c.name}</span>
                        {inTie(ws, c) && <span className="rounded-[3px] border border-[#A3A3A3] px-1.5 text-[11px] font-normal leading-[18px] text-[#525252]">Near-tie</span>}
                        <span className="w-9 text-right font-mono text-[13px] tabular-nums">{score(c)}</span>
                      </li>
                    );
                  })}
                </ul>
              </li>
            ))}
          </ul>
          <Exclusions result={audit} />
          <p className={`mt-2 ${small} ${muted}`}>{RANKING_NOTE}</p>
          <p className={`mt-1 ${small} ${muted}`}>Arrows move, Enter selects.</p>

          <div className={`mt-6 flex items-baseline justify-between border-b border-[#171717] pb-1.5 ${small}`}>
            <span id="wa-variants" className="scroll-mt-36 font-semibold text-[#171717]">Variants in this case</span>
            <span className={muted}>{ws.variants.length}</span>
          </div>
          <ul>
            {ws.variants.map((v) => (
              <li key={v.key} className={`border-b ${rule} py-2 text-[13px] leading-[18px]`}>
                <span className="font-medium">{v.name}</span>
                <span className={`block ${small} ${muted}`}>
                  {v.level?.label ?? "No level"} · {v.targetable === null ? "Not recorded" : v.targetable ? "Targetable" : "Not targetable"}
                  {matches.some((m) => m.key === v.key) ? ` · matched to ${current.name}` : ""}
                </span>
                <VariantMeasurements variant={v} />
              </li>
            ))}
          </ul>
        </nav>

        <article aria-label="Candidate report" className="min-w-0 max-w-[1040px]">
          <div aria-live="polite" className="sr-only">{announce}</div>
          {headingBlock}

          {view === "sources" ? (
            <section aria-labelledby="wa-sources" className="mt-5">
              <div className="flex items-center gap-3">
                <button type="button" className={button} onClick={backFromSources}>← Back to {current.name} report</button>
                <span className={`${small} ${muted}`}>Returns to the same scroll position</span>
              </div>
              <h3 ref={sourcesHeading} tabIndex={-1} id="wa-sources" className="scroll-mt-48 mt-5 text-[17px] font-semibold outline-none focus-visible:underline">
                Sources for {current.name}
              </h3>
              <p className={`text-[13px] ${muted}`}>
                {rows.length ? `${word(rows.length)} listed ${rows.length === 1 ? "provider" : "providers"} for ${current.name} · exact records not stored` : "No provider was recorded for this candidate."}
              </p>
              {rows.length > 0 && (
                <table className="mt-3 w-full table-fixed border-collapse text-left text-[13px] leading-[19px]">
                  <thead>
                    <tr className={`border-b border-[#171717] ${small} ${muted}`}>
                      <th scope="col" className="w-[15%] py-1.5 font-normal">Provider</th>
                      <th scope="col" className="w-[20%] py-1.5 font-normal">What it provides</th>
                      <th scope="col" className="w-[14%] py-1.5 font-normal">Recorded value</th>
                      <th scope="col" className="w-[16%] py-1.5 font-normal">Saved citation</th>

                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.name} className={`border-b ${rule} align-top`}>
                        <th scope="row" className="py-2.5 font-semibold">{r.name}</th>
                        <td className="py-2.5">{r.provides}</td>
                        <td className="py-2.5 font-mono tabular-nums">{r.value === "Listed" ? "Provider name only" : "Association " + r.value}</td>
                        <td className="py-2.5">Not stored</td>

                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {rows.some(row => row.link) && <section className="mt-5 border-t border-[#E5E5E5] pt-3">
                <h4 className="mb-2 text-[13px] font-semibold">Live provider pages</h4>
                <ul className="space-y-2">{rows.map(row => row.link && <li key={row.name}>
                  <External href={row.link.href} note={row.note}>{row.link.label}</External>
                </li>)}</ul>
              </section>}
              {current.hidden.length > 0 && (
                <div className="mt-4">
                  <h4 className="text-[13px] font-semibold">Other scoring inputs ({current.hidden.length})</h4>
                  <ul className={`mt-1 divide-y divide-[#E5E5E5] border-y ${rule} text-[13px]`}>
                    {current.hidden.map((h) => <li key={h.name} className="flex justify-between py-2"><span>{h.name}</span><span className={muted}>{h.reason} · value not in this result</span></li>)}
                  </ul>
                </div>
              )}
              <div className={`mt-6 border-t ${rule} pt-3`}>
                <p className={`${small} font-semibold uppercase tracking-[0.02em] text-[#525252]`}>Across this case</p>
                <p className="mt-1 text-[13px]">{word(caseProviders.length)} evidence {caseProviders.length === 1 ? "provider" : "providers"} across {total} {total === 1 ? "candidate" : "candidates"}: {caseProviders.join(", ") || "none listed"}</p>
              </div>
              <CaseProvenance result={audit} />
            </section>
          ) : (
            <>
              {peer && (
                <section aria-label="Near-tie" className="mt-4 border border-[#A3A3A3]">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 text-[13px]">
                    <strong className="whitespace-nowrap">Near-tie</strong>
                    <span className="tabular-nums">{current.name} {score(current)} · {peer.name} {score(peer)}</span>
                    <span className={muted}>Why the {Math.abs(Number(score(current)) - Number(score(peer))).toFixed(2)} score gap exists: Not recorded</span>
                    <button ref={compareTrigger} type="button" aria-expanded={compareOpen} aria-controls="wa-compare" className={button} onClick={compareOpen ? closeCompare : openCompare}>
                      {compareOpen ? "Close comparison" : "Compare with " + peer.name}
                    </button>
                  </div>
                  {compareOpen && (
                    <div id="wa-compare" className="border-t border-[#E5E5E5] px-3 py-1">
                      <h3 ref={compareHeading} tabIndex={-1} className="scroll-mt-40 text-[13px] font-semibold focus-visible:underline">Recorded evidence for {current.name} and {peer.name}</h3>
                      <table className="mt-1 w-full table-fixed text-left text-xs leading-4">
                        <thead><tr className="border-b border-[#A3A3A3]"><th scope="col" className="w-[38%] py-1">Field</th><th scope="col" className="break-words">{current.name}</th><th scope="col" className="break-words">{peer.name}</th></tr></thead>
                        {["Recorded differences", "Not recorded for either", "Same for both"].map(group => {
                          const groupRows = comparison.filter(row => row.group === group);
                          return groupRows.length > 0 && <tbody key={group}>
                            <tr className="bg-[#F5F5F5]"><th colSpan={3} scope="rowgroup" className="py-0.5">{group}</th></tr>
                            {groupRows.map(row => <tr key={row.field} className="border-b border-[#E5E5E5]">
                              <th scope="row" className="py-0.5 pr-2 font-normal text-[#525252]">{row.field}</th>
                              <td className="break-words pr-2 tabular-nums">{row.values[0] ?? "Not recorded"}</td><td className="break-words tabular-nums">{row.values[1] ?? "Not recorded"}</td>
                            </tr>)}
                          </tbody>;
                        })}
                      </table>
                    </div>
                  )}
                </section>
              )}
              <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(230px,31%)]">
                <section aria-labelledby="wa-why">
                  <h3 id="wa-why" className="border-b border-[#171717] pb-1.5 text-[17px] font-semibold">Why it appears</h3>
                  <dl className="text-[13.5px] leading-[20px]">
                    <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Rank in this case</dt>
                      <dd>
                        <strong>{current.rank} of {total}</strong> · {current.score === null ? "Score not recorded" : `Score ${current.score.toFixed(2)}`}
                      </dd>
                    </div>
                    <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Evidence group</dt>
                      <dd>{current.tierInfo.heading}{current.tierInfo.note && <span className={`block ${small} ${muted}`}>{current.tierInfo.note}</span>}</dd>
                    </div>
                    <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Variant evidence</dt>
                      <dd>
                        {matches.length ? matches.map((v) => <span key={v.key} className="block">{[v.name, v.hgvs, v.classification, v.level?.label].filter(Boolean).join(" · ")}</span>) : "No variant-specific level linked to this candidate."}
                        {matches.length > 0 && <span className={`block ${small} ${muted}`}>Variant-level annotation</span>}
                      </dd>
                    </div>
                    <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Approval</dt>
                      <dd>{current.approval.label}, as reported <span className={muted}>· {current.approval.qualifier ? `indication: ${current.approval.qualifier}` : current.summaryIndication ? `${current.summaryIndication} (case summary)` : "indication not recorded"}</span></dd>
                    </div>
                    <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Matched terms</dt>
                      <dd className="flex flex-wrap gap-1.5">
                        {matchedTerms.length ? matchedTerms.map((t) => <span key={t} className="rounded-[3px] border border-[#E5E5E5] bg-[#F5F5F5] px-1.5 font-mono text-[12px] leading-[20px]">{t}</span>) : <span className={muted}>Matched terms were not supplied.</span>}
                      </dd>
                    </div>
                  </dl>
                </section>

                <aside aria-labelledby="wa-records">
                  <h3 id="wa-records" className="border-b border-[#171717] pb-1.5 text-[17px] font-semibold">Source records</h3>
                  <p className="mt-2 text-[13.5px] leading-[20px]">
                    {rows.length ? <><strong>{word(rows.length)} {rows.length === 1 ? "source" : "sources"} for {current.name}</strong> · exact records not stored</> : <strong>No sources listed for {current.name}</strong>}
                  </p>
                  {rows.length > 0 && (
                    <ul className={`mt-2 divide-y divide-[#E5E5E5] border-y ${rule}`}>
                      {rows.map((r) => (
                        <li key={r.name} className="grid grid-cols-[1fr_auto] gap-x-3 py-2 text-[13px] leading-[19px]">
                          <span className="font-medium">{r.name}</span>
                          <span className="font-mono tabular-nums">{r.value === "Listed" ? "Provider name only" : "Association " + r.value}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  <button ref={sourcesTrigger} type="button" className={`mt-3 ${button}`} onClick={openSources}>Inspect sources for {current.name} →</button>
                </aside>
              </div>

              {literature && <section aria-labelledby="wa-literature" className="mt-6">
                <h3 id="wa-literature" className="border-b border-[#171717] pb-1.5 text-[17px] font-semibold">Clinical literature</h3>
                <div className="mt-2 text-[13.5px] leading-5">
                  <h4 className="font-semibold">{literature.title} · {current.name}</h4>
                  <p>{literature.finding}</p>
                  <p className={muted}>{literature.limitation}</p>
                  <div className="my-1 flex flex-wrap gap-x-4 underline">
                    <a href={literature.href} target="_blank" rel="noreferrer">{literature.citation} ↗</a>
                    <a href={"https://clinicaltrials.gov/study/" + literature.trialId} target="_blank" rel="noreferrer">{literature.trialId} ↗</a>
                  </div>
                  <p className={small}>Selected reading for this example, independent of the case score.</p>
                </div>
              </section>}


              <section aria-labelledby="wa-mech" className="mt-8">
                <h3 id="wa-mech" className="border-b border-[#171717] pb-1.5 text-[15px] font-semibold">Mechanism and identifiers</h3>
                <dl className="text-[13.5px] leading-[20px]">
                  <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                    <dt className={muted}>Mechanism</dt>
                    <dd>{current.mechanism ?? <span className={muted}>Mechanism not reported</span>}</dd>
                  </div>
                  <div className={`grid grid-cols-[minmax(95px,30%)_minmax(0,1fr)] gap-4 border-b ${rule} py-2.5`}>
                    <dt className={muted}>Identifiers</dt>
                    <dd>{aliases.length > 0 && <span className="mb-1 block">Drug code: {aliases.join(", ")}</span>}
                      {current.chembl ? (
                        <span className="flex flex-wrap items-baseline gap-x-4">
                          <span className="font-mono text-[12.5px]">{current.chembl}</span>
                          <External href={`https://www.ebi.ac.uk/chembl/compound_report_card/${encodeURIComponent(current.chembl)}/`} note="Resolves the ID at EBI; not a stored evidence record">ChEMBL record</External>
                        </span>
                      ) : <span className={muted}>Not recorded</span>}
                    </dd>
                  </div>
                </dl>
              </section>
              <details ref={limitsRef} className="mt-6 scroll-mt-40">
                <summary id="wa-gaps" className="cursor-pointer scroll-mt-40 border-b border-[#171717] py-2 text-[15px] font-semibold">Evidence limits <span className={`${small} ${muted} font-normal`}>· {ws.gaps.length} case and variant gaps</span></summary>
                <div className="mt-3 grid gap-5 lg:grid-cols-3">
                  <div>
                    <h4 className="text-[13.5px] font-semibold">For {current.name}</h4>
                    <p className={`${small} ${muted}`}>Candidate-specific limits</p>
                    <div className="mt-2"><GapList items={items} /></div>
                  </div>
                  <div>
                    {variantLimits.map(({ variant, matched, gaps }) => (
                      <div key={variant.key} className="mb-4">
                        <h4 className="text-[13.5px] font-semibold">For {variant.name}</h4>
                        <p className={small}>{matched ? "Matched variant" : "Case context only"} · {gaps.length} gaps</p>
                        <div className="mt-2"><GapList items={gaps} /></div>
                      </div>
                    ))}
                  </div>
                  <div>
                    <h4 className="text-[13.5px] font-semibold">Across this case</h4>
                    <p className={`${small} ${muted}`}>{caseGaps.length} gaps that apply to every candidate</p>
                    <div className="mt-2"><GapList items={caseGaps} /></div>
                  </div>
                </div>
              </details>


            </>
          )}
        </article>
      </div>
    </div>
  );
}
