"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { DEMO_REPURPOSING, DEMO_RESULTS } from "@/lib/demo-data";
import { OFF_LABEL_FIXTURE } from "@/lib/off-label-fixture";
import { buildCase, GAP_LABELS, sourceRow, type GapState, type WsCandidate, type WsCase, type WsVariant } from "@/lib/workspace";

type Scenario = "initial" | "compare" | "sources" | "sparse";
type Item = { item: string; state: GapState; note: string };

const SCENARIOS: { key: Scenario; label: string }[] = [
  { key: "initial", label: "1 · Initial view" },
  { key: "compare", label: "2 · Comparison open" },
  { key: "sources", label: "3 · Source inspection" },
  { key: "sparse", label: "4 · Sparse case" },
];

const DEMO = buildCase(DEMO_RESULTS, DEMO_REPURPOSING.candidates, { demo: true });
const SPARSE = buildCase(DEMO_RESULTS, [{ ...OFF_LABEL_FIXTURE, evidence_sources: [] }], { demo: true });

const STATES: GapState[] = ["not_supplied", "not_assessed", "not_recorded", "lookup_failed"];
const WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
const RANKING_NOTE = "Scores rank candidates within this case. They are not response probabilities.";
const CITATION_NOTE = "The result records provider names. The original evidence records and citations were not saved with this candidate.";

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
const pdfName = (ws: WsCase, c: WsCandidate) => `${ws.title.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}-${c.name.toLowerCase()}-evidence-review.pdf`;

function matchesFor(ws: WsCase, c: WsCandidate): WsVariant[] {
  const terms = new Set(c.matched.map((t) => t.trim().toUpperCase()));
  return ws.variants.filter((v) => terms.has(v.name.toUpperCase()));
}

function peersFor(ws: WsCase, c: WsCandidate): WsCandidate[] {
  const names = ws.nearTies.flatMap((t) => (t.name === c.name ? [t.above] : t.above === c.name ? [t.name] : []));
  return ws.candidates.filter((x) => x.id !== c.id && names.includes(x.name));
}

function inTie(ws: WsCase, c: WsCandidate) {
  return ws.nearTies.some((t) => t.name === c.name || t.above === c.name);
}

function approvalLine(c: WsCandidate) {
  return `${c.approval.label} · ${c.approval.qualifier ? `indication: ${c.approval.qualifier}` : "indication not stored in this result"}`;
}

function candidateItems(c: WsCandidate): Item[] {
  const items: Item[] = [];
  if (!c.approval.qualifier) items.push({ item: "Indication", state: "not_recorded", note: "indication not stored in this result" });
  if (c.sources.length) items.push({ item: "Exact source records", state: "not_recorded", note: `Saved citation for ${c.sources.map(provider).join(" and ")}: not stored` });
  else items.push({ item: "Sources", state: "not_recorded", note: "No provider was recorded for this candidate." });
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
    const link = sourceRow(s, c, ws.lead).lookup;
    const note = base.name === "OncoKB" ? `Starts a new search for ${ws.lead?.name ?? "this gene"}; not the record used` : base.name === "OpenTargets" ? `Today's drug page, not the record behind ${base.value}` : "";
    return { ...base, link: link && base.name === "OpenTargets" ? { ...link, label: "Open OpenTargets drug page" } : link, note };
  });
}

export function ConceptA() {
  const [scenario, setScenario] = useState<Scenario>("initial");
  const [activeId, setActiveId] = useState(DEMO.candidates[0].id);
  const [focusIdx, setFocusIdx] = useState(0);
  const [compareOpen, setCompareOpen] = useState(false);
  const [view, setView] = useState<"report" | "sources">("report");
  const [announce, setAnnounce] = useState("");
  const [url, setUrl] = useState("");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const compareTrigger = useRef<HTMLButtonElement>(null);
  const compareHeading = useRef<HTMLHeadingElement>(null);
  const sourcesTrigger = useRef<HTMLButtonElement>(null);
  const sourcesHeading = useRef<HTMLHeadingElement>(null);
  const exportHeading = useRef<HTMLHeadingElement>(null);
  const options = useRef<(HTMLLIElement | null)[]>([]);
  const savedScroll = useRef(0);
  const booted = useRef(false);

  const ws = scenario === "sparse" ? SPARSE : DEMO;
  const current = ws.candidates.find((c) => c.id === activeId) ?? ws.candidates[0];
  const total = ws.candidates.length;
  const matches = matchesFor(ws, current);
  const peers = peersFor(ws, current);
  const peer = peers[0] ?? null;
  const caseGaps = ws.gaps.filter((g) => g.scope === null);
  const variantScope = matches.length ? matches : ws.lead ? [ws.lead] : [];
  const otherVariants = ws.variants.filter((v) => !variantScope.some((m) => m.key === v.key));
  const rows = sourceRows(ws, current);
  const items = candidateItems(current);
  const flat = ws.groups.flatMap((g) => g.items);
  const caseProviders = Array.from(new Set(ws.candidates.flatMap((c) => c.sources.map(provider))));

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const s = q.get("scenario");
    const cand = q.get("candidate");
    const sc = SCENARIOS.some((x) => x.key === s) ? (s as Scenario) : "initial";
    const base = sc === "sparse" ? SPARSE : DEMO;
    const found = base.candidates.find((c) => c.id === cand) ?? base.candidates[0];
    setScenario(sc);
    setActiveId(found.id);
    setFocusIdx(base.groups.flatMap((g) => g.items).findIndex((c) => c.id === found.id));
    setCompareOpen(sc === "compare");
    setView(sc === "sources" ? "sources" : "report");
    booted.current = true;
  }, []);

  useEffect(() => {
    if (!booted.current) return;
    const q = new URLSearchParams(window.location.search);
    q.set("scenario", scenario);
    q.set("candidate", current.id);
    window.history.replaceState(window.history.state, "", `${window.location.pathname}?${q.toString()}`);
    setUrl(`?candidate=${current.id}`);
  }, [scenario, current.id]);

  const pickScenario = (s: Scenario) => {
    const base = s === "sparse" ? SPARSE : DEMO;
    setScenario(s);
    setActiveId(base.candidates[0].id);
    setFocusIdx(0);
    setCompareOpen(s === "compare");
    setView(s === "sources" ? "sources" : "report");
    window.scrollTo({ top: 0 });
  };

  const select = (c: WsCandidate) => {
    setActiveId(c.id);
    setFocusIdx(flat.findIndex((x) => x.id === c.id));
    setCompareOpen(false);
    setView("report");
    setAnnounce(`${c.name}, rank ${c.rank} of ${total}`);
    later(() => headingRef.current?.focus());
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
    later(() => sourcesHeading.current?.focus({ preventScroll: true }));
  };
  const backFromSources = () => {
    setView("report");
    later(() => {
      window.scrollTo({ top: savedScroll.current });
      sourcesTrigger.current?.focus({ preventScroll: true });
    });
  };
  const toExport = () => {
    setView("report");
    later(() => {
    exportHeading.current?.scrollIntoView({ block: "start" });
    exportHeading.current?.focus({ preventScroll: true });
    });
  };

  const compareRows: { q: string; values: (c: WsCandidate) => string }[] = [
    { q: "Case score", values: (c) => (c.score === null ? "Unrecorded" : c.score.toFixed(2)) },
    { q: "Evidence group", values: (c) => c.tierInfo.heading },
    { q: "Variant evidence", values: (c) => matchesFor(ws, c).map((v) => `${v.name} · ${v.level?.label ?? "Level not recorded"}`).join(", ") || "No variant-specific level linked to this candidate." },
    { q: "Approval", values: (c) => c.approval.label },
    { q: "Indication", values: (c) => c.approval.qualifier ?? "Not recorded" },
    { q: "OpenTargets association", values: (c) => (c.sources.some((s) => s.startsWith("OpenTargets")) && c.opentargets !== null ? c.opentargets.toFixed(2) : "Not listed") },
    { q: "Matched terms", values: (c) => c.matched.join(" · ") || "Not supplied" },
    { q: "Sources listed", values: (c) => c.sources.map(provider).join(" · ") || "None listed" },
    { q: "Saved citation", values: (c) => (c.sources.length ? "Not stored" : "No sources listed") },
    { q: "Other scoring inputs", values: (c) => (c.hidden.length ? `${c.hidden.map((h) => h.name).join(", ")} (values not saved)` : "None") },
    { q: "Per-rule breakdown", values: () => "Not recorded" },
  ];

  const evidenceLimits = [
    current.sources.length ? "Exact citations not stored" : "No sources listed",
    "Per-rule breakdown not recorded",
    ...(current.approval.qualifier ? [] : ["Indication not recorded"]),
    ...(matches.length ? [] : ["No variant-specific level linked to this candidate"]),
  ];

  const headingBlock = (
    <div className="flex items-start justify-between gap-6 border-l-2 border-[#171717] bg-white pl-4">
      <div className="min-w-0">
        <p className={`${small} ${muted}`}>
          <span className="font-mono tabular-nums text-[#171717]">{current.rank}</span> of {total} in this case · {current.tierInfo.heading} · score{" "}
          <span className="font-mono tabular-nums text-[#171717]">{score(current)}</span>
        </p>
        <h2 ref={headingRef} tabIndex={-1} id="wa-report" className="mt-0.5 text-[30px] font-semibold leading-[36px] tracking-[-0.03em] text-[#171717] outline-none focus-visible:underline focus-visible:decoration-2 focus-visible:underline-offset-4">
          {current.name}
        </h2>
        <p className="mt-0.5 text-[14px] leading-[20px]">
          <span className={muted}>{matches.length ? "Matched variant" : "Case context"} </span>
          <span className="font-medium text-[#171717]">{matches.map((v) => v.name).join(", ") || ws.title}</span>
          <span className={muted}> · {ws.tumor}</span>
        </p>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1 pt-1">
        <button type="button" className={button} onClick={toExport}>Export {current.name} PDF</button>
        <span className={`${small} ${muted}`}>Exports the selected candidate only</span>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-white text-[#171717]">
      <div className="flex h-14 items-center gap-4 border-b border-[#A3A3A3] bg-[#F5F5F5] px-6">
        <p className="text-[13px] font-semibold">Wireframe A · Candidate report</p>
        <div role="group" aria-label="Scenario" className="flex gap-1">
          {SCENARIOS.map((s) => (
            <button key={s.key} type="button" aria-pressed={scenario === s.key} onClick={() => pickScenario(s.key)} className={`h-8 rounded-[3px] border px-2.5 text-[12.5px] ${focusRing} ${scenario === s.key ? "border-[#171717] bg-white font-semibold" : "border-[#E5E5E5] bg-[#F5F5F5] text-[#525252] hover:bg-white"}`}>
              {s.label}
            </button>
          ))}
        </div>
        <p className={`ml-auto ${small} ${muted}`}>Scenario bar, not part of the design: subtract its 56px from offsets</p>
      </div>

      <header className="sticky top-0 z-20 border-b border-[#A3A3A3] bg-white">
        <div className="flex h-12 items-center gap-3 px-6">
          <h1 className="shrink-0 whitespace-nowrap text-[15px] font-semibold tracking-[-0.01em]">{ws.title}</h1>
          <span className="shrink-0 whitespace-nowrap text-[14px] text-[#525252]">{ws.tumor}</span>
          <span aria-hidden="true" className="h-5 w-px bg-[#E5E5E5]" />
          {ws.demo && <Token>Demo case</Token>}
          <Token>Analysis · {analysisLabel(ws)}</Token>
          <Token strong>Oncologist review · {reviewLabel(ws)}</Token>
          <span className={`ml-auto min-w-0 truncate ${small} ${muted}`}>
            {word(total)} {total === 1 ? "candidate" : "candidates"} · {ws.variants.length} variants · {ws.gaps.length} gaps in this case
          </span>
          <span className="shrink-0 whitespace-nowrap rounded-[3px] bg-[#F5F5F5] px-2 py-1 font-mono text-[11.5px] text-[#525252]" title="The selection lives in the URL">{url || `?candidate=${current.id}`}</span>
        </div>
        {scenario === "sparse" && (
          <p className={`border-t ${rule} bg-[#F5F5F5] px-6 py-1.5 ${small} ${muted}`}>
            <strong className="font-semibold text-[#171717]">Sparse case (derived from demo data)</strong> · Osimertinib is the only candidate and its evidence_sources list is emptied. No values were added.
          </p>
        )}
      </header>

      <a href="#wa-report" onClick={(e) => { e.preventDefault(); headingRef.current?.focus(); }} className="sr-only focus:not-sr-only focus:absolute focus:left-6 focus:z-30 focus:bg-white focus:px-3 focus:py-2 focus:text-[13px] focus:outline focus:outline-2 focus:outline-[#171717]">
        Skip to {current.name} report
      </a>

      <div className="grid grid-cols-[300px_minmax(0,1fr)] gap-8 px-6 pt-4 pb-24">
        <nav aria-label="Ranked candidates" className={`sticky self-start ${scenario === "sparse" ? "top-[84px]" : "top-[64px]"}`}>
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
          <p className={`mt-2 ${small} ${muted}`}>{RANKING_NOTE}</p>
          <p className={`mt-1 ${small} ${muted}`}>Arrows move, Enter selects.</p>

          <div className={`mt-6 flex items-baseline justify-between border-b border-[#171717] pb-1.5 ${small}`}>
            <span className="font-semibold text-[#171717]">Variants in this case</span>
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
              <h3 ref={sourcesHeading} tabIndex={-1} id="wa-sources" className="mt-5 text-[17px] font-semibold outline-none focus-visible:underline">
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
                      <th scope="col" className="py-1.5 font-normal">Provider page (live)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.name} className={`border-b ${rule} align-top`}>
                        <th scope="row" className="py-2.5 font-semibold">{r.name}</th>
                        <td className="py-2.5">{r.provides}</td>
                        <td className="py-2.5 font-mono tabular-nums">{r.value}</td>
                        <td className="py-2.5">Not stored</td>
                        <td className="py-2.5">{r.link ? <External href={r.link.href} note={r.note}>{r.link.label}</External> : <span className={muted}>No link</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <dl className={`mt-4 grid grid-cols-3 gap-4 border-y ${rule} py-3 ${small}`}>
                <div><dt className="font-semibold text-[#171717]">Listed provider</dt><dd className={muted}>The result saved the provider&apos;s name. &quot;Listed&quot; means no value came with it.</dd></div>
                <div><dt className="font-semibold text-[#171717]">Saved citation</dt><dd className={muted}>A stored reference to the exact record. None is saved in this result.</dd></div>
                <div><dt className="font-semibold text-[#171717]">Provider page (live)</dt><dd className={muted}>A link built from the gene or ChEMBL id. It opens today&apos;s page in a new tab.</dd></div>
              </dl>
              <div className="mt-4 bg-[#F5F5F5] px-4 py-3">
                <h4 className="text-[13px] font-semibold">Citation availability</h4>
                <p className={`mt-0.5 text-[13px] ${muted}`}>{CITATION_NOTE}</p>
              </div>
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
            </section>
          ) : (
            <>
              {peer ? (
                <section aria-label="Near-tie" className="mt-4 border border-[#A3A3A3]">
                  <div className="flex min-h-11 items-center gap-3 px-4 py-2 text-[13.5px]">
                    <span className="font-semibold">Near-tie</span>
                    <span>
                      {peer.name} <span className="font-mono tabular-nums">{score(peer)}</span>, one rank {peer.rank > current.rank ? "below" : "above"}.
                      <span className={muted}> This result doesn&apos;t record why the scores differ.</span>
                    </span>
                    {!compareOpen && <button ref={compareTrigger} type="button" aria-expanded={false} aria-controls="wa-compare" className={`ml-auto ${button}`} onClick={openCompare}>Compare with {peer.name}</button>}
                  </div>
                  {compareOpen && (
                    <div id="wa-compare" onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); closeCompare(); } }} className={`border-t border-[#A3A3A3]`}>
                      <div className="flex items-center gap-3 px-4 pt-3">
                        <h3 ref={compareHeading} tabIndex={-1} className="text-[15px] font-semibold outline-none focus-visible:underline">{current.name} and {peer.name}, question by question</h3>
                        <span className={`${small} ${muted}`}>Fixed row order · Esc closes</span>
                        <button ref={compareTrigger} type="button" aria-expanded={true} aria-controls="wa-compare" className={`ml-auto ${button}`} onClick={closeCompare}>Close comparison</button>
                      </div>
                      <table className="mt-2 w-full table-fixed border-collapse text-left text-[13px] leading-[19px]">
                        <thead>
                          <tr className={`border-b border-[#171717] ${small}`}>
                            <th scope="col" className={`w-[22%] px-4 py-1.5 font-normal ${muted}`}>Question</th>
                            {[current, peer].map((c) => (
                              <th key={c.id} scope="col" className={`px-3 py-1.5 font-semibold ${c.id === current.id ? "border-l-2 border-l-[#171717] bg-[#F5F5F5]" : ""}`}>
                                <span className={`font-mono font-normal ${muted}`}>{c.rank}</span> {c.name}
                              </th>
                            ))}
                            <th scope="col" className={`w-[11%] px-3 py-1.5 font-normal ${muted}`}>Recorded</th>
                          </tr>
                        </thead>
                        <tbody>
                          {compareRows.map((r) => {
                            const a = r.values(current);
                            const b = r.values(peer);
                            const same = a === b;
                            return (
                              <tr key={r.q} className={`border-b ${rule} align-top`}>
                                <th scope="row" className={`px-4 py-2 font-normal ${muted}`}>{r.q}</th>
                                <td className={`px-3 py-2 ${r.q === "Case score" || r.q === "OpenTargets association" ? "font-mono tabular-nums" : ""} border-l-2 border-l-[#171717]`}>{a}</td>
                                <td className={`px-3 py-2 ${r.q === "Case score" || r.q === "OpenTargets association" ? "font-mono tabular-nums" : ""}`}><span className={same ? muted : ""}>{b}</span></td>
                                <td className={`px-3 py-2 ${same ? muted : "font-semibold"}`}>{same ? "Shared" : "Differs"}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                      <div className="bg-[#F5F5F5] px-4 py-3 text-[13px] leading-[19px]">
                        <p className="font-semibold">This result doesn&apos;t explain the {Math.abs(Number(score(current)) - Number(score(peer))).toFixed(2)} difference: no per-rule breakdown is saved.</p>
                        {current.score !== null && peer.score !== null && (
                          <p className={muted}>
                            Raw scores {current.score} and {peer.score} (difference {Math.abs(current.score - peer.score).toFixed(4)}) display as {score(current)} and {score(peer)}. The rows marked Differs are recorded values, not causes.
                          </p>
                        )}
                        <p className={muted}>{RANKING_NOTE}</p>
                      </div>
                    </div>
                  )}
                </section>
              ) : (
                <p className={`mt-4 border border-[#E5E5E5] px-4 py-2.5 text-[13px] ${muted}`}>
                  No near-tie: {total === 1 ? "this is the only ranked candidate in the case." : "no adjacent candidate scores within 0.02."}
                </p>
              )}

              <div className="mt-6 grid grid-cols-[minmax(0,1fr)_320px] gap-8">
                <section aria-labelledby="wa-why">
                  <h3 id="wa-why" className="border-b border-[#171717] pb-1.5 text-[17px] font-semibold">Why it appears</h3>
                  <dl className="text-[13.5px] leading-[20px]">
                    <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Rank in this case</dt>
                      <dd>
                        <strong>{current.rank} of {total}</strong> · {current.score === null ? "Score not recorded" : `Score ${current.score.toFixed(2)}`}
                        <span className={`block ${small} ${muted}`} data-limit="first">{RANKING_NOTE}</span>
                      </dd>
                    </div>
                    <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Evidence group</dt>
                      <dd>{current.tierInfo.heading}{current.tierInfo.note && <span className={`block ${small} ${muted}`}>{current.tierInfo.note}</span>}</dd>
                    </div>
                    <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Variant evidence</dt>
                      <dd>
                        {matches.length ? matches.map((v) => <span key={v.key} className="block">{v.name} · {v.level?.label ?? "Level not recorded"}</span>) : "No variant-specific level linked to this candidate."}
                        {matches.length > 0 && <span className={`block ${small} ${muted}`}>The level belongs to the variant. Candidate-specific evidence record not stored.</span>}
                      </dd>
                    </div>
                    <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Approval</dt>
                      <dd>{current.approval.label}, as reported <span className={muted}>· {current.approval.qualifier ? `indication: ${current.approval.qualifier}` : "indication not stored in this result"}</span></dd>
                    </div>
                    <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                      <dt className={muted}>Matched terms</dt>
                      <dd className="flex flex-wrap gap-1.5">
                        {current.matched.length ? current.matched.map((t) => <span key={t} className="rounded-[3px] border border-[#E5E5E5] bg-[#F5F5F5] px-1.5 font-mono text-[12px] leading-[20px]">{t}</span>) : <span className={muted}>Matched terms were not supplied.</span>}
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
                          <span className="font-mono tabular-nums">{r.value}</span>
                          <span className={`${small} ${muted}`}>Saved citation · Not stored</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className={`mt-2 ${small} ${muted}`}>{rows.length ? CITATION_NOTE : "No provider was recorded for this candidate."}</p>
                  <button ref={sourcesTrigger} type="button" className={`mt-3 ${button}`} onClick={openSources}>Inspect sources for {current.name} →</button>
                </aside>
              </div>

              <section aria-labelledby="wa-gaps" className="mt-8">
                <div className="flex items-baseline gap-4 border-b border-[#171717] pb-1.5">
                  <h3 id="wa-gaps" className="text-[17px] font-semibold">What this record leaves uncertain</h3>
                  <p className={`${small} ${muted}`}>
                    {STATES.map((s) => `${GAP_LABELS[s]} ${ws.gaps.filter((g) => g.state === s).length}`).join(" · ")} · counts are the {ws.gaps.length} gaps in this case
                  </p>
                </div>
                <div className="mt-3 grid grid-cols-3 gap-6">
                  <div>
                    <h4 className="text-[13.5px] font-semibold">For {current.name}</h4>
                    <p className={`${small} ${muted}`}>{items.length} stated on this candidate, outside the case gap count</p>
                    <div className="mt-2"><GapList items={items} /></div>
                  </div>
                  <div>
                    {variantScope.map((v) => {
                      const vg = ws.gaps.filter((g) => g.scope === v.name);
                      return (
                        <div key={v.key}>
                          <h4 className="text-[13.5px] font-semibold">For {v.name}</h4>
                          <p className={`${small} ${muted}`}>{matches.length ? `Matched variant · ${vg.length} gaps` : `Case context, not matched to ${current.name} · ${vg.length} gaps`}</p>
                          <div className="mt-2"><GapList items={vg} /></div>
                        </div>
                      );
                    })}
                    {otherVariants.map((v) => (
                      <p key={v.key} className={`mt-3 ${small} ${muted}`}>
                        For {v.name} (not matched to {current.name}): {ws.gaps.filter((g) => g.scope === v.name).map((g) => `${g.item}, ${GAP_LABELS[g.state].toLowerCase()}`).join("; ")}
                      </p>
                    ))}
                  </div>
                  <div>
                    <h4 className="text-[13.5px] font-semibold">Across this case</h4>
                    <p className={`${small} ${muted}`}>{caseGaps.length} gaps that apply to every candidate</p>
                    <div className="mt-2"><GapList items={caseGaps} /></div>
                  </div>
                </div>
              </section>

              <section aria-labelledby="wa-mech" className="mt-8">
                <h3 id="wa-mech" className="border-b border-[#171717] pb-1.5 text-[15px] font-semibold">Mechanism and identifiers</h3>
                <dl className="text-[13.5px] leading-[20px]">
                  <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                    <dt className={muted}>Mechanism</dt>
                    <dd>{current.mechanism ?? <span className={muted}>Mechanism not reported</span>}</dd>
                  </div>
                  <div className={`grid grid-cols-[140px_1fr] gap-4 border-b ${rule} py-2.5`}>
                    <dt className={muted}>Identifier</dt>
                    <dd>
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

              <section aria-labelledby="wa-export" className="mt-10">
                <div className="flex items-baseline gap-4 border-b border-[#171717] pb-1.5">
                  <h3 ref={exportHeading} tabIndex={-1} id="wa-export" className="scroll-mt-[72px] text-[15px] font-semibold outline-none focus-visible:underline">What the PDF would export</h3>
                  <p className={`${small} ${muted}`}>Wireframe: no file is generated. File name {pdfName(ws, current)}</p>
                </div>
                <div className="mt-4 grid grid-cols-[minmax(0,1fr)_260px] gap-8">
                  <div className="border border-[#A3A3A3] bg-white px-8 py-6 text-[12.5px] leading-[18px]">
                    <div className={`grid grid-cols-4 gap-3 border-b border-[#171717] pb-2 ${small}`}>
                      <div><span className={`block ${muted}`}>Case</span>{ws.title} · {ws.tumor}</div>
                      <div><span className={`block ${muted}`}>Selected candidate</span><strong>{current.name}</strong></div>
                      <div><span className={`block ${muted}`}>Oncologist review</span>{reviewLabel(ws)}</div>
                      <div><span className={`block ${muted}`}>Status</span>{ws.demo ? "Demo case · not a real patient" : `Analysis ${analysisLabel(ws)}`}</div>
                    </div>
                    <p className={`mt-1 ${small} ${muted}`}>Running header, repeated on every page</p>
                    <div className="mt-4 bg-[#F5F5F5] px-3 py-2">
                      <span className="font-semibold">Evidence limits</span> · {evidenceLimits.join(" · ")}
                    </div>
                    <p className="mt-4 text-[18px] font-semibold">{current.name}</p>
                    <p>{matches.length ? "Matched variant" : "Case context"} {matches.map((v) => v.name).join(", ") || ws.title} · {ws.tumor}</p>
                    <p className="mt-1">Score {score(current)} · Rank {current.rank} of {total}. {RANKING_NOTE}{peer ? ` Near-tie with ${peer.name} (${score(peer)}); this result doesn't record why the scores differ.` : ""}</p>
                    {[
                      ["Why it appears", [current.tierInfo.heading, ...current.matched].join(" · ")],
                      ["Variant evidence", matches.length ? `${matches.map((v) => `${v.name} · ${v.level?.label ?? "Level not recorded"}`).join(", ")}. Candidate-specific evidence record not stored.` : "No variant-specific level linked to this candidate."],
                      ["Approval", `${current.approval.label}, as reported · ${current.approval.qualifier ? `indication: ${current.approval.qualifier}` : "indication not stored in this result"}`],
                      ["Sources", current.sources.length ? `${current.sources.join(", ")}. Exact lookup record not stored in this result.` : "No verified source on this row"],
                      ["Side effects", "Not supplied in this result"],
                      ["Mechanism", current.mechanism ?? "Not reported"],
                      ...(current.chembl ? [["Identifiers", current.chembl]] : []),
                    ].map(([k, v]) => (
                      <div key={k} className={`mt-3 grid grid-cols-[120px_1fr] gap-3 border-t ${rule} pt-2`}>
                        <span className={`${small} uppercase tracking-[0.02em] ${muted}`}>{k}</span>
                        <span>{v}</span>
                      </div>
                    ))}
                    <p className={`mt-5 border-t ${rule} pt-2 ${small} ${muted}`}>Research prototype, not a medical device. Every result needs oncologist review.</p>
                  </div>
                  <div className={`${small} ${muted}`}>
                    <p className="font-semibold text-[#171717]">Order follows the report</p>
                    <p className="mt-1">Identity and review status first, evidence limits before evidence, mechanism and identifiers last.</p>
                    <p className="mt-4 font-semibold text-[#171717]">Not in this file</p>
                    <ul className="mt-1 list-disc pl-4">
                      <li>Other candidates and comparison values</li>
                      <li>Variants not matched to {current.name}</li>
                      <li>Case gaps (named in Evidence limits only)</li>
                      <li>Provider page links</li>
                    </ul>
                    <p className="mt-4 font-semibold text-[#171717]">Changed from today&apos;s PDF</p>
                    <ul className="mt-1 list-disc pl-4">
                      <li>Oncologist review moves from last line to the running header</li>
                      <li>Variant evidence prints only a matched variant&apos;s level</li>
                      <li>Near-tie line states the shown gap, not the 0.02 threshold</li>
                    </ul>
                  </div>
                </div>
              </section>
            </>
          )}
        </article>
      </div>
    </div>
  );
}
