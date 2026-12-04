"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";
import type { ShotData } from "@/components/atlas/product-shot";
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

const DARK_TONE = { mut: "text-[#A8A2B3]", line: "divide-[#342F3E] border-[#342F3E]", on: "text-[#F2EFF7]", off: "text-[#A8A2B3] hover:text-[#F2EFF7]", dot: "bg-[#B9A8EC]", dotOff: "border-[#6B6378]", link: "text-[#DCD2F7]", ring: "focus-visible:outline-[#B9A8EC]" };

export function Hero3d({ data, look = "lavender", box = false, threads = true, lens = true }: { data: ShotData; look?: Look; box?: boolean; threads?: boolean; lens?: boolean }) {
  const dark = look === "night";
  const T = dark
    ? { mut: "text-[#A59FB3]", line: "divide-[#3A3347] border-[#3A3347]", on: "text-[#F2EFF7]", off: "text-[#A59FB3] hover:text-[#F2EFF7]", dot: "bg-[#B9A8EC]", dotOff: "border-[#6B6378]", link: "text-[#DCD2F7]", ring: "focus-visible:outline-[#B9A8EC]" }
    : { mut: "text-[#625E68]", line: "divide-[#E2DEE6] border-[#E2DEE6]", on: "text-[#24212B]", off: "text-[#625E68] hover:text-[#24212B]", dot: "bg-[#69518C]", dotOff: "border-[#B9B4C2]", link: "text-[#5B4381]", ring: "focus-visible:outline-[#69518C]" };
  const { ws, list, caseHref } = data;
  const rows = list.filter((c) => drugKey(c.name));
  const [id, setId] = useState(rows[0]?.id ?? "");
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const reduce = useReducedMotion() ?? false;
  const current = rows.find((c) => c.id === id) ?? rows[0];
  const key = current ? drugKey(current.name)! : "sotorasib";
  const U = box ? DARK_TONE : T;
  const hg = /^p\.([A-Za-z]{3})(\d+)([A-Za-z]{3})$/.exec((data.ws.variants.find((v) => rows[0]?.matched.some((t) => t.toUpperCase() === v.name.toUpperCase()))?.hgvs ?? "").trim());
  const lensData = lens && hg ? { from: hg[1], to: hg[3], pos: hg[2], hgvs: hg[0] } : null;
  const currentVariant = current ? ws.variants.find((v) => current.matched.some((t) => t.toUpperCase() === v.name.toUpperCase())) : undefined;
  const sources = current ? [...(current.sources.includes("OncoKB") ? ["OncoKB"] : []), ...(current.opentargets != null ? [`OpenTargets association ${current.opentargets.toFixed(2)}`] : [])] : [];

  const choose = (index: number) => {
    setId(rows[index].id);
    refs.current[index]?.focus();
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

  return (
    <div className="w-full min-w-0">
      <div className={`${box ? "h-[340px]" : "h-[460px]"} w-full`}>
        <Scene drug={key} look={look} threads={threads} lens={lensData} still={reduce} label={`3D structure of KRAS G12C with ${current?.name ?? "the drug"} covalently bound at Cys12`} />
      </div>
      <p className={`mt-1 text-[13px] ${T.mut}`}>
        KRAS G12C · Crystal structure {STRUCTURE[key].pdb} ({STRUCTURE[key].res} Å) · Drag to rotate
      </p>
      <div className={box ? "mt-3 overflow-hidden rounded-lg border border-white/10 bg-[#1A1820] shadow-[0_1px_2px_rgba(0,0,0,0.12)]" : ""}>
      <div role="radiogroup" aria-label="Candidates" className={box ? `divide-y border-b px-4 ${U.line}` : `mt-4 divide-y border-y ${T.line}`}>
        {rows.map((c, index) => {
          const on = c.id === current?.id;
          const variant = ws.variants.find((v) => c.matched.some((t) => t.toUpperCase() === v.name.toUpperCase()));
          return (
            <button
              key={c.id}
              ref={(el) => {
                refs.current[index] = el;
              }}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on ? 0 : -1}
              onClick={() => setId(c.id)}
              onKeyDown={(e) => onKey(e, index)}
              className={`grid w-full grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)_56px] items-center gap-4 px-1 py-3 text-left text-[15px] outline-none transition-colors duration-200 motion-reduce:transition-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] ${U.ring} ${on ? U.on : U.off}`}
            >
              <span className={`flex items-center gap-3 font-medium ${on ? U.on : ""}`}>
                <span aria-hidden="true" className={`h-2 w-2 rounded-full ${on ? U.dot : `border ${U.dotOff}`}`} />
                {c.name}
              </span>
              <span>{variant?.short ?? variant?.name ?? "Not recorded"}</span>
              <span>{variant?.level?.short ?? "Not recorded"}</span>
              <span className="text-right tabular-nums">{c.score?.toFixed(2) ?? "—"}</span>
            </button>
          );
        })}
      </div>
      {box && current && (
        <dl className="px-4 pb-4 pt-1 text-[14px] leading-6 text-[#F2EFF7]">
          <div className="grid grid-cols-[88px_1fr] gap-4 py-2.5">
            <dt className="text-[#A8A2B3]">Biomarker</dt>
            <dd>{currentVariant?.name ?? <span className="text-[#D9A55B]">Not recorded</span>}{currentVariant?.hgvs && <span className="ml-2 text-[#A8A2B3]">({currentVariant.hgvs})</span>}</dd>
          </div>
          <div className="grid grid-cols-[88px_1fr] gap-4 border-t border-[#342F3E] py-2.5">
            <dt className="text-[#A8A2B3]">Evidence</dt>
            <dd>{currentVariant?.level?.meaning ?? <span className="text-[#D9A55B]">Not recorded</span>}</dd>
          </div>
          <div className="flex items-baseline justify-between gap-4 border-t border-[#342F3E] pt-3 text-[13px] leading-5 text-[#A8A2B3]">
            <p><span className="mr-3">Sources</span>{sources.length ? sources.join(" · ") : <span className="text-[#D9A55B]">Not recorded</span>}</p>
            <Link href={`${caseHref}?view=candidates&candidate=${encodeURIComponent(current.id)}`} className="shrink-0 rounded-[2px] text-sm font-medium text-[#DCD2F7] underline underline-offset-4 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#B9A8EC]">View the demo case →</Link>
          </div>
        </dl>
      )}
      </div>
      <div className={`mt-3 flex items-baseline justify-between gap-6 text-[13px] leading-5 ${T.mut}`}>
        <p>The structures show where each drug binds. They do not explain the scores, which rank candidates within this case and are not response probabilities.</p>
        {current && !box && (
          <Link href={`${caseHref}?view=candidates&candidate=${encodeURIComponent(current.id)}`} className={`shrink-0 rounded-[2px] text-sm font-medium underline underline-offset-4 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 ${T.link} ${T.ring}`}>
            View the demo case →
          </Link>
        )}
      </div>
    </div>
  );
}
