"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";
import { Pill, ShieldCheck } from "lucide-react";
import type { ShotData } from "@/components/atlas/product-shot";
import { NEAR_TIE, type WsCandidate } from "@/lib/workspace";
import { sendLink, type LinkDetail, type LinkKey } from "@/components/atlas/story-thread";
import { THREAD_X } from "@/components/atlas/proof-constants";
import type { DrugKey, Look } from "@/components/atlas/hero-3d-scene";

const Scene = dynamic(() => import("@/components/atlas/hero-3d-scene"), { ssr: false });

const STRUCTURE: Record<DrugKey, { pdb: string; res: string }> = {
  sotorasib: { pdb: "6OIM", res: "1.65" },
  adagrasib: { pdb: "6UT0", res: "1.94" },
};

function drugKey(name: string): DrugKey | null {
  const n = name.toLowerCase();
  return n === "sotorasib" || n === "adagrasib" ? n : null;
}

const LIT = "rounded-[4px] bg-[#E9E1FA] shadow-[0_0_0_4px_#E9E1FA]";
const CELL = "transition-[background-color,box-shadow] duration-150";

export function ProofStructure({ data, look = "ink", onSelect }: { data: ShotData; look?: Look; onSelect?: (id: string) => void }) {
  const { ws, list, caseHref } = data;
  const rows = list.filter((c) => drugKey(c.name));
  const [id, setOwnId] = useState(rows[0]?.id ?? "");
  const select = useRef(onSelect);
  useEffect(() => {
    select.current = onSelect;
  }, [onSelect]);
  const setId = (next: string) => {
    setOwnId(next);
    select.current?.(next);
  };
  const [flash, setFlash] = useState<string | null>(null);
  const [link, setLink] = useState<LinkDetail>({ key: null });
  const shot = useRef<HTMLDivElement>(null);
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const reduce = useReducedMotion() ?? false;
  const current = rows.find((c) => c.id === id) ?? rows[0];
  const key = current ? drugKey(current.name)! : "sotorasib";
  const variant = current ? ws.variants.find((v) => current.matched.some((t) => t.toUpperCase() === v.name.toUpperCase())) : undefined;
  const hg = /^p\.([A-Za-z]{3})(\d+)([A-Za-z]{3})$/.exec((variant?.hgvs ?? "").trim());
  const lens = hg ? { from: hg[1], to: hg[3], pos: hg[2], hgvs: hg[0] } : null;
  const lit = (k: LinkKey) => link.key === k;

  useEffect(() => {
    const onLink = (e: Event) => setLink((e as CustomEvent<LinkDetail>).detail);
    window.addEventListener("atlas:link", onLink);
    return () => window.removeEventListener("atlas:link", onLink);
  }, []);

  useEffect(() => {
    let io: IntersectionObserver | null = null;
    let timer = 0;
    const onPick = (e: Event) => {
      const { id: pickId, instant } = (e as CustomEvent<{ id: string; instant: boolean }>).detail;
      const row = refs.current[pickId];
      const frame = shot.current;
      if (!row || !frame) return;
      io?.disconnect();
      window.clearTimeout(timer);
      setFlash(null);
      setOwnId(pickId);
      select.current?.(pickId);
      window.scrollTo({ top: frame.getBoundingClientRect().top + window.scrollY - 96, behavior: instant ? "auto" : "smooth" });
      row.focus({ preventScroll: true });
      if (instant) return;
      io = new IntersectionObserver(
        ([entry]) => {
          if (!entry.isIntersecting) return;
          io?.disconnect();
          setFlash(pickId);
          timer = window.setTimeout(() => setFlash(null), 1100);
        },
        { threshold: 1 },
      );
      io.observe(row);
    };
    window.addEventListener("atlas:pick", onPick);
    return () => {
      window.removeEventListener("atlas:pick", onPick);
      io?.disconnect();
      window.clearTimeout(timer);
    };
  }, []);

  const choose = (index: number) => {
    setId(rows[index].id);
    refs.current[rows[index].id]?.focus();
  };
  const onKey = (e: React.KeyboardEvent, index: number) => {
    const last = rows.length - 1;
    let next = -1;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") next = index === last ? 0 : index + 1;
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") next = index === 0 ? last : index - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    if (next < 0) return;
    e.preventDefault();
    choose(next);
  };
  const rowLink = (el: EventTarget, rowId: string): LinkDetail => {
    const k = (el as HTMLElement).closest<HTMLElement>("[data-link]")?.dataset.link as LinkKey | undefined;
    return k ? { key: k } : { key: "drug", id: rowId };
  };

  if (!current) return null;

  return (
    <div ref={shot} data-shot className="relative w-full min-w-0 pb-4">
      <span data-thread-in aria-hidden="true" className="pointer-events-none absolute top-0 hidden h-px w-px lg:block" style={{ left: `${THREAD_X * 100}%` }} />
      <div className="h-[460px] w-full">
        <Scene drug={key} look={look} threads lens={lens} forceShow={lit("variant")} still={reduce} label={`3D structure of KRAS G12C with ${current.name} covalently bound at Cys12`} />
      </div>
      <p className="mt-1 text-[13px] text-[#625E68]">
        KRAS G12C · Crystal structure {STRUCTURE[key].pdb} ({STRUCTURE[key].res} Å) · Drag to rotate
      </p>
      <div className="mt-4 overflow-hidden rounded-[12px] border border-[#E4E0D8] bg-[#FDFCFA] shadow-[0_0_0_1px_rgba(60,50,30,0.02),0_2px_4px_rgba(60,50,30,0.04),0_12px_24px_-6px_rgba(60,50,30,0.08),0_32px_64px_-24px_rgba(60,50,30,0.18)]">
        <div className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,0.8fr)_minmax(0,1fr)_72px] items-center gap-4 border-b border-[#ECE8E1] bg-[#F8F6F1] px-4 py-2.5 text-[12px] font-medium text-[#8A8590]">
          <span className="pl-11">Candidate</span>
          <span>Variant</span>
          <span>Evidence</span>
          <span className="text-right">Score</span>
        </div>
        <div role="radiogroup" aria-label="Candidates" className="divide-y divide-[#ECE8E1]">
          {rows.map((c, index) => {
            const on = c.id === current.id;
            const v = ws.variants.find((item) => c.matched.some((t) => t.toUpperCase() === item.name.toUpperCase()));
            const drugLit = lit("drug") && link.id === c.id;
            const pdb = STRUCTURE[drugKey(c.name)!].pdb;
            return (
              <button
                key={c.id}
                id={`shot-row-${c.id}`}
                ref={(el) => {
                  refs.current[c.id] = el;
                }}
                type="button"
                role="radio"
                aria-checked={on}
                tabIndex={on ? 0 : -1}
                onClick={() => setId(c.id)}
                onKeyDown={(e) => onKey(e, index)}
                onMouseOver={(e) => sendLink(rowLink(e.target, c.id))}
                onMouseLeave={() => sendLink({ key: null })}
                onFocus={() => sendLink({ key: "drug", id: c.id })}
                onBlur={() => sendLink({ key: null })}
                className={`group relative grid w-full scroll-mt-28 grid-cols-[minmax(0,1.3fr)_minmax(0,0.8fr)_minmax(0,1fr)_72px] items-center gap-4 px-4 py-3.5 text-left text-[15px] outline-none transition-colors duration-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[#69518C] motion-reduce:transition-none ${flash === c.id ? "bg-[#E9E1FA]" : on ? "bg-[#F3F0EA] text-[#221E2B]" : "text-[#615B69] hover:bg-[#F8F6F1] hover:text-[#221E2B]"} ${drugLit ? "shadow-[inset_0_0_0_1px_rgba(105,81,140,0.45)]" : ""}`}
              >
                <span aria-hidden="true" className={`absolute inset-y-0 left-0 w-[2px] bg-[#221E2B] transition-opacity duration-200 ${on ? "opacity-100" : "opacity-0"}`} />
                <span className="flex min-w-0 items-center gap-3">
                  <span aria-hidden="true" className={`grid h-8 w-8 shrink-0 place-items-center rounded-full border transition-colors duration-200 ${on ? "border-[#221E2B] bg-[#221E2B] text-[#F7F5F0]" : "border-[#E4E0D8] bg-[#FDFCFA] text-[#8A8590] group-hover:border-[#CFCAC1] group-hover:text-[#615B69]"}`}>
                    <Pill className="h-[15px] w-[15px]" strokeWidth={1.75} />
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate font-medium leading-5">{c.name}</span>
                    <span className="block font-mono text-[11px] leading-4 text-[#857F8C]">PDB {pdb}</span>
                  </span>
                </span>
                <span data-link="variant" className="font-mono text-[13px]">
                  <span className={`${CELL} ${lit("variant") ? LIT : ""}`}>{v?.short ?? v?.name ?? "Not recorded"}</span>
                </span>
                <span data-link="evidence">
                  <span className={`inline-flex items-center gap-1.5 rounded-full border border-[#E4E0D8] bg-[#FDFCFA] py-0.5 pl-1.5 pr-2.5 text-[12px] font-medium text-[#221E2B] ${CELL} ${lit("evidence") ? LIT : ""}`}>
                    <ShieldCheck aria-hidden="true" className="h-3.5 w-3.5 text-[#615B69]" strokeWidth={2} />
                    {v?.level?.short ?? "Not recorded"}
                  </span>
                </span>
                <span className={`text-right text-[17px] font-semibold tabular-nums tracking-[-0.01em] ${on ? "text-[#221E2B]" : "text-[#615B69]"}`}>{c.score?.toFixed(2) ?? "—"}</span>
              </button>
            );
          })}
        </div>
      </div>
      <div className="mt-3 flex items-baseline justify-between gap-6 text-[13px] leading-5 text-[#625E68]">
        <p>The structures show where each drug binds. They do not explain the scores, which rank candidates within this case and are not response probabilities.</p>
        <Link href={`${caseHref}?view=candidates&candidate=${encodeURIComponent(current.id)}`} className="shrink-0 rounded-[2px] text-sm font-medium text-[#5B4381] underline underline-offset-4 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#69518C]">
          View the demo case →
        </Link>
      </div>
    </div>
  );
}

type Field = { label: string; value: (c: WsCandidate, ws: ShotData["ws"]) => string; compare: boolean };

const FIELDS: Field[] = [
  { label: "Approval", value: (c) => c.approval.label, compare: true },
  { label: "OncoKB", value: (c, ws) => { const level = variantFor(c, ws)?.level; return level ? `Level ${level.code}` : "Not recorded"; }, compare: true },
  { label: "Sources", value: (c) => (c.sources.length ? c.sources.map((s) => s.replace(/\s+assoc\.?\s*[\d.]+$/, "")).join(" · ") : "None recorded"), compare: true },
  { label: "OpenTargets", value: (c) => c.opentargets?.toFixed(2) ?? "Not recorded", compare: true },
  { label: "Mechanism", value: (c) => c.mechanism ?? "Not recorded", compare: false },
];

function variantFor(c: WsCandidate, ws: ShotData["ws"]) {
  return ws.variants.find((v) => c.matched.some((t) => t.toUpperCase() === v.name.toUpperCase()));
}

function joinWords(words: string[]) {
  if (words.length < 2) return words.join("");
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

export function ProofEvidence({ data, id }: { data: ShotData; id?: string }) {
  const { ws, list } = data;
  const rows = list.filter((c) => drugKey(c.name));
  const current = rows.find((c) => c.id === id) ?? rows[0];
  const other = rows.find((c) => c.id !== current?.id);
  if (!current) return null;

  const compared = other ? FIELDS.filter((f) => f.compare) : [];
  const differs = new Set(compared.filter((f) => f.value(current, ws) !== f.value(other!, ws)).map((f) => f.label));
  const same = compared.filter((f) => !differs.has(f.label)).map((f) => f.label === "OncoKB" ? "OncoKB level" : f.label.toLowerCase());
  const gap = other && current.score != null && other.score != null ? Math.abs(current.score - other.score) : null;

  return (
    <div className="mt-10 border-t border-[#E4E0D8] pt-6" aria-live="polite">
      <p className="text-[13px] text-[#8A8590]">Evidence for the selected candidate</p>
      <p className="mt-1 text-[18px] font-semibold tracking-[-0.01em] text-[#221E2B]">
        {current.name}
        <span className="font-normal text-[#8A8590]"> · rank {list.indexOf(current) + 1}</span>
      </p>
      <dl className="mt-4 divide-y divide-[#ECE8E1] border-y border-[#ECE8E1] text-[14px] leading-5">
        {FIELDS.map((f) => (
          <div key={f.label} className="grid grid-cols-[104px_minmax(0,1fr)] gap-4 py-2.5">
            <dt className="text-[#8A8590]">{f.label}</dt>
            <dd className={differs.has(f.label) ? "font-medium text-[#221E2B]" : "text-[#615B69]"}>
              {f.value(current, ws)}
              {differs.has(f.label) && other ? <span className="font-normal text-[#8A8590]"> vs {f.value(other, ws)}</span> : null}
            </dd>
          </div>
        ))}
      </dl>
      {other ? (
        <p className="mt-4 text-[13px] leading-5 text-[#615B69]">
          {same.length ? `Same ${joinWords(same)} as ${other.name}. ` : ""}
          {differs.size ? `Only ${joinWords([...differs])} ${differs.size > 1 ? "differ" : "differs"}. ` : ""}
          {gap != null && gap < NEAR_TIE ? `The scores are ${gap.toFixed(2)} apart, within the ${NEAR_TIE.toFixed(2)} near-tie margin, so treat the order as close.` : ""}
        </p>
      ) : null}
    </div>
  );
}
