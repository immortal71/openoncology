"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";
import { Pill, ShieldCheck } from "lucide-react";
import type { ShotData } from "@/components/atlas/product-shot";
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

export function ProofStructure({ data, look = "ink" }: { data: ShotData; look?: Look }) {
  const { ws, list, caseHref } = data;
  const rows = list.filter((c) => drugKey(c.name));
  const [id, setId] = useState(rows[0]?.id ?? "");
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
      setId(pickId);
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
      <div className="mt-4 overflow-hidden rounded-[12px] border border-[#E4E0D8] bg-[#FDFCFA] shadow-[0_1px_2px_rgba(60,50,30,0.04),0_12px_32px_-18px_rgba(60,50,30,0.12)]">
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
