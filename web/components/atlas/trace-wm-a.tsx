"use client";

import { motion } from "framer-motion";
import { ArrowDown, ArrowUpDown, Check, CircleDashed, Minus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { RULES, STATE, effectLabel, type Effect } from "./trace-example";

type Src = "onco" | "ot" | "absent";
type Seg = { key: string; src: Src; from: number; to: number; label: string; name: string };
type Row = { id: string; title: string; sub: string; segs: Seg[] };

const EASE = [0.4, 0, 0.2, 1] as const;
const ROW_H = 28;
const GAP = 64;
const CHART_H = ROW_H * 3 + GAP * 2;
const CAP = 0.08;

const CARD = "#0F1011";
const TEXT = "#F7F8F8";
const MUTED = "#8A8F98";
const RULE = "#232427";
const FILL: Record<Src, string> = { onco: "#E6E8EB", ot: "#E57BA1", absent: "transparent" };
const INK: Record<Src, string> = { onco: "#0F1011", ot: "#0F1011", absent: "#62666D" };
const RIBBON: Record<Src, string> = { onco: "url(#rb-onco)", ot: "url(#rb-ot)", absent: "transparent" };

const ABSENT = [
  { key: "dd", name: "DiffDock", w: 0.15, label: "0.15" },
  { key: "civic", name: "CIViC", w: 0.1, label: "0.10" },
  { key: "cp", name: "ClinicalPhase", w: 0.1, label: "0.10" },
  { key: "am", name: "AlphaMissense", w: 0.1, label: "0.10" },
];

function rows(r1: boolean): Row[] {
  const s = r1 ? 0.1 : 1;
  const onco = 0.727 * s;
  let x = 0.55;
  const absent = ABSENT.map((a) => {
    const seg: Seg = { key: a.key, src: "absent", from: x, to: x + a.w, label: a.label, name: a.name };
    x += a.w;
    return seg;
  });
  return [
    {
      id: "nominal",
      title: "Nominal weight",
      sub: "0.55 present · 0.45 absent",
      segs: [
        { key: "onco", src: "onco", from: 0, to: 0.4, label: "0.40", name: "OncoKB" },
        { key: "ot", src: "ot", from: 0.4, to: 0.55, label: "0.15", name: "OpenTargets" },
        ...absent,
      ],
    },
    {
      id: "share",
      title: "Share of present weight",
      sub: "Present weight rescaled to 1",
      segs: [
        { key: "onco", src: "onco", from: 0, to: 0.727, label: "0.727", name: "OncoKB" },
        { key: "ot", src: "ot", from: 0.727, to: 1, label: "0.273", name: "OpenTargets" },
      ],
    },
    {
      id: "sum",
      title: "Share × score",
      sub: "The sum is the base score",
      segs: [
        { key: "onco", src: "onco", from: 0, to: onco, label: "", name: "OncoKB" },
        { key: "ot", src: "ot", from: onco, to: onco + 0.1365, label: "", name: "OpenTargets" },
      ],
    },
  ];
}

const k = (v: number) => (v * 1000).toFixed(2);

function ribbon(a0: number, a1: number, b0: number, b1: number, y0: number, y1: number) {
  const m = (y0 + y1) / 2;
  return `M${k(a0)},${y0} L${k(a1)},${y0} C${k(a1)},${m} ${k(b1)},${m} ${k(b1)},${y1} L${k(b0)},${y1} C${k(b0)},${m} ${k(a0)},${m} ${k(a0)},${y0} Z`;
}

function useStill() {
  const [still, setStill] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setStill(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  return still;
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(840);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, w };
}

function Was({ show, children }: { show: boolean; children: React.ReactNode }) {
  return (
    <span aria-hidden={!show} className={`ml-2 whitespace-nowrap text-[13px] font-normal leading-5 ${show ? "" : "hidden sm:invisible"}`} style={{ color: MUTED }}>
      was {children}
    </span>
  );
}

function EffectMark({ e }: { e: Effect }) {
  const cls = "mt-[3px] h-3.5 w-3.5 shrink-0";
  if (e.kind === "num") return <ArrowDown className={cls} strokeWidth={2} color="#EB5757" aria-hidden="true" />;
  if (e.kind === "applies") return <Check className={cls} strokeWidth={2} color="#D0D6E0" aria-hidden="true" />;
  if (e.kind === "depends") return <CircleDashed className={cls} strokeWidth={2} color="#8A8F98" aria-hidden="true" />;
  if (e.kind === "small") return <ArrowUpDown className={cls} strokeWidth={2} color="#8A8F98" aria-hidden="true" />;
  return <Minus className={cls} strokeWidth={2} color="rgba(255,255,255,0.45)" aria-hidden="true" />;
}

function RuleStrip({ r1, changed, still }: { r1: boolean; changed: boolean; still: boolean }) {

  return (
    <ol className="grid grid-cols-2 items-stretch gap-2 sm:grid-cols-3 lg:grid-cols-6">
      {RULES.map((rule, i) => {
        const e = r1 ? rule.r1 : rule.l1;
        const prev = r1 ? rule.l1 : rule.r1;
        const hit = e.kind === "num";
        const flipped = changed && effectLabel(e) !== effectLabel(prev);
        const radius = "12px";
        return (
          <motion.li
            key={rule.verb}
            className={`group/rule relative flex min-w-0 ${hit ? "z-10" : "z-0"}`}
            initial={still ? false : { opacity: 0.78, y: 8 }}
            animate={still ? { opacity: 1, y: 0 } : undefined}
            whileInView={still ? undefined : { opacity: 1, y: 0 }}
            viewport={{ once: true, amount: 0.25 }}
            transition={still ? { duration: 0 } : { duration: 0.45, delay: i * 0.07, ease: [0.2, 0, 0, 1] }}
          >
            <div
              className="flex min-w-0 flex-1 p-px"
              style={{
                borderRadius: radius,
                backgroundColor: hit ? "rgba(235,87,87,0.45)" : "rgba(255,255,255,0.14)",
                transition: still ? "none" : "background-color 300ms cubic-bezier(0.4,0,0.2,1)",
              }}
            >
              <div
                className="flex min-w-0 flex-1 flex-col gap-3 px-4 pb-5 pt-4"
                style={{
                  borderRadius: "11px",
                  backgroundColor: hit ? "#161718" : "#0F1011",
                  boxShadow: "inset 0 1px 0 rgba(255,255,255,0.08)",
                  transition: still ? "none" : "background-color 300ms cubic-bezier(0.4,0,0.2,1)",
                }}
              >
                <p className="flex items-baseline gap-2">
                  <span className="font-mono text-[12px] leading-4 tabular-nums text-[#9AA0AA]">{i + 1}</span>
                  <span className="text-[15px] font-[590] leading-5 tracking-[-0.011em] text-[#F7F8F8]">{rule.verb}</span>
                </p>
                <p className="flex-1 text-[13px] leading-5 text-[#8A8F98]">{rule.rule.replace(/-/g, "‑")}</p>
                <div className="flex min-h-[76px] flex-col border-t border-white/[0.06] pt-3">
                  <p className="flex items-start gap-1.5 text-[13px] leading-5" style={{ color: hit ? "#EB5757" : e.kind === "na" ? "rgba(255,255,255,0.5)" : "#F7F8F8" }}>
                    <EffectMark e={e} />
                    <span className={hit ? "font-mono text-[13px] font-medium tabular-nums" : ""}>{effectLabel(e)}</span>
                  </p>
                  {flipped ? <p className="mt-1 text-[12px] leading-4 text-[#F7F8F8]/45">was {effectLabel(prev)}</p> : null}
                </div>
              </div>
            </div>
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 rounded-[12px] border border-white/20 opacity-0 motion-safe:transition-opacity motion-safe:duration-150 [@media(hover:hover)]:group-hover/rule:opacity-100"
            />
          </motion.li>
        );
      })}
    </ol>
  );
}

export function TraceWmA({ r1, changed }: { r1: boolean; changed: boolean }) {
  const still = useStill();
  const bar = useWidth<HTMLDivElement>();
  const [focus, setFocus] = useState<Src | null>(null);

  const data = rows(r1);
  const st = r1 ? STATE.r1 : STATE.l1;
  const was = r1 ? STATE.l1 : STATE.r1;
  const total = data[2].segs[1].to;
  const dur = still ? 0 : 0.6;
  const widthTr = still ? "none" : "left 600ms cubic-bezier(0.4,0,0.2,1), width 600ms cubic-bezier(0.4,0,0.2,1), opacity 200ms linear";
  const factor = r1 ? "0.10" : "1.00";
  const exact = r1 ? "0.2092" : "0.8635";

  const op = (src: Src) => (focus ? (focus === src ? 1 : 0.3) : 1);
  const fits = (seg: Seg) => (seg.to - seg.from) * bar.w >= seg.label.length * 8 + 14;

  const [n, s, c] = data;
  const y1 = ROW_H * 2 + GAP;
  const y2 = (ROW_H + GAP) * 2;
  const ribbons: { key: string; src: Src; d: string }[] = [
    { key: "a-onco", src: "onco", d: ribbon(0, 0.4, 0, 0.727, ROW_H, ROW_H + GAP) },
    { key: "a-ot", src: "ot", d: ribbon(0.4, 0.55, 0.727, 1, ROW_H, ROW_H + GAP) },
    { key: "b-onco", src: "onco", d: ribbon(0, 0.727, c.segs[0].from, c.segs[0].to, y1, y2) },
    { key: "b-ot", src: "ot", d: ribbon(0.727, 1, c.segs[1].from, c.segs[1].to, y1, y2) },
  ];

  return (
    <div className="flex flex-col gap-8 motion-reduce:[&_*]:!transition-none">
      <figure
        className="min-w-0 overflow-x-auto rounded-[12px] border px-5 pb-6 pt-6 sm:px-8 sm:pb-8 sm:pt-8"
        style={{ backgroundColor: CARD, color: TEXT, borderColor: "rgba(255,255,255,0.08)", boxShadow: "inset 0 1px 0 rgba(255,255,255,0.04)", fontFeatureSettings: '"cv01", "ss03"' }}
      >
        <header className="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between sm:gap-10">
          <div className="max-w-[460px]">
            <h3 className="text-[20px] font-[590] leading-[28px] tracking-[-0.012em]">How available sources combine</h3>
            <p className="mt-2 text-[15px] leading-[21px] tracking-[-0.011em]" style={{ color: MUTED }}>
              {st.level} illustration. OncoKB and OpenTargets are present; their weights are rescaled. Missing sources are left out, not scored zero.
            </p>
          </div>
          <div className="shrink-0 text-left sm:text-right">
            <p className="text-[14px] leading-5" style={{ color: "#8A8F98" }}>
              Base score
            </p>
            <p className="mt-1 text-[56px] font-[510] leading-[60px] tracking-[-0.035em] tabular-nums">{st.base}</p>
            <p className="mt-2 text-[14px] leading-5" style={{ color: MUTED }}>
              From 2 of 6 sources
              <Was show={changed}>{was.base}</Was>
            </p>
          </div>
        </header>

        <div className="mt-14 hidden grid-cols-[192px_minmax(0,1fr)] gap-x-5 sm:grid" onPointerLeave={() => setFocus(null)}>
          <div className="relative" style={{ height: CHART_H }}>
            {data.map((row, i) => (
              <div key={row.id} className="absolute inset-x-0 flex flex-col justify-center" style={{ top: i * (ROW_H + GAP), height: ROW_H }}>
                <p className="text-[15px] font-[590] leading-5 tracking-[-0.011em]">{row.title}</p>
                <p className="text-[13px] leading-[18px]" style={{ color: MUTED }}>
                  {row.sub}
                </p>
              </div>
            ))}
          </div>

          <div ref={bar.ref} className="relative mr-12" style={{ height: CHART_H }}>
            {[0.25, 0.5, 0.75, 1].map((t) => (
              <span key={t} aria-hidden="true" className="pointer-events-none absolute -bottom-3 top-0 w-px" style={{ left: `${t * 100}%`, backgroundColor: "rgba(255,255,255,0.04)" }} />
            ))}
            <div aria-hidden="true" className="absolute inset-x-0 -top-10 h-9">
              {n.segs.map((seg) => (
                <span
                  key={seg.key}
                  className={`absolute bottom-0 text-[13px] leading-4 ${seg.src === "absent" ? "font-normal" : "font-semibold"}`}
                  style={{
                    left: `${seg.from * 100}%`,
                    width: `calc(${(seg.to - seg.from) * 100}% - 4px)`,
                    color: seg.src === "absent" ? MUTED : TEXT,
                    opacity: op(seg.src),
                    transition: still ? "none" : "opacity 200ms linear",
                  }}
                >
                  {seg.name.replace("ClinicalPhase", "Clinical​Phase").replace("AlphaMissense", "Alpha​Missense")}
                </span>
              ))}
            </div>

            <svg aria-hidden="true" viewBox={`0 0 1000 ${CHART_H}`} preserveAspectRatio="none" className="pointer-events-none absolute inset-0 h-full w-full">
              <defs>
                <linearGradient id="rb-onco" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor="#E6E8EB" stopOpacity="0.09" />
                  <stop offset="1" stopColor="#E6E8EB" stopOpacity="0.03" />
                </linearGradient>
                <linearGradient id="rb-ot" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor="#E57BA1" stopOpacity="0.22" />
                  <stop offset="1" stopColor="#E57BA1" stopOpacity="0.08" />
                </linearGradient>
              </defs>
              {ribbons.map((r) => (
                <motion.path key={r.key} initial={false} animate={{ d: r.d, opacity: focus && focus !== r.src ? 0.3 : 1 }} transition={{ duration: dur, ease: EASE }} fill={RIBBON[r.src]} />
              ))}
            </svg>

            {[n, s, c].map((row, i) => (
              <div key={row.id} className="absolute inset-x-0" style={{ top: i * (ROW_H + GAP), height: ROW_H }}>
                {row.segs.map((seg) => {
                  const pad0 = seg.from === 0 ? 0 : 1;
                  const pad1 = seg.to >= 0.9999 ? 0 : 1;
                  return (
                    <button
                      type="button"
                      key={seg.key}
                      aria-label={row.title + ", " + seg.name + (seg.src === "absent" ? ", absent, not 0" : "") + (seg.label ? ", " + seg.label : "")}
                      className="absolute inset-y-0 flex cursor-default items-center justify-center overflow-hidden rounded-[4px] outline-none focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#F7F8F8]"
                      style={{
                        left: `calc(${seg.from * 100}% + ${pad0}px)`,
                        width: `calc(${(seg.to - seg.from) * 100}% - ${pad0 + pad1}px)`,
                        backgroundColor: FILL[seg.src],
                        border: seg.src === "absent" ? "1px dashed rgba(255,255,255,0.14)" : "none",
                        boxShadow: seg.src === "absent" ? "none" : "inset 0 1px 0 rgba(255,255,255,0.35)",
                        opacity: op(seg.src),
                        transition: widthTr,
                      }}
                      data-seg={`${row.id}-${seg.key}`}
                      onPointerEnter={() => setFocus(seg.src)}
                      onFocus={() => setFocus(seg.src)}
                      onBlur={() => setFocus(null)}
                    >
                      {seg.label && fits(seg) ? (
                        <span className="whitespace-nowrap font-mono text-[12.5px] font-medium leading-4 tabular-nums" style={{ color: INK[seg.src] }}>
                          {seg.label}
                        </span>
                      ) : null}
                    </button>
                  );
                })}
                {i === 2 ? (
                  <div
                    className="pointer-events-none absolute inset-y-0 right-0 flex items-center gap-2 whitespace-nowrap rounded-[3px] pl-3"
                    style={{ left: `calc(${total * 100}% + 2px)`, transition: still ? "none" : "left 600ms cubic-bezier(0.4,0,0.2,1)" }}
                  >
                    <span className="text-[15px] font-[590] tabular-nums">{st.base}</span>
                    {r1 ? <span className="text-[15px] font-semibold tabular-nums text-[#EB5757]">→ 0.08</span> : null}
                  </div>
                ) : null}
                {i === 2 && r1 ? (
                  <>
                    <div
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-y-0"
                      style={{
                        left: `${CAP * 100}%`,
                        width: `${(total - CAP) * 100}%`,
                        backgroundImage: "repeating-linear-gradient(135deg, rgba(15,16,17,0.55) 0 1px, transparent 1px 6px)",
                      }}
                    />
                    <div aria-hidden="true" className="pointer-events-none absolute -bottom-2 -top-2 w-[2px] -translate-x-1/2 bg-[#EB5757]" style={{ left: `${CAP * 100}%` }} />
                    <p className="pointer-events-none absolute -top-6 whitespace-nowrap text-[13px] font-medium leading-4 text-[#EB5757]" style={{ left: `calc(${CAP * 100}% - 1px)` }}>
                      Cap 0.08
                    </p>
                  </>
                ) : null}
              </div>
            ))}
          </div>

          <div />
          <div className="relative mr-12 mt-4 h-5">
            {[0, 0.25, 0.5, 0.75, 1].map((t) => (
              <span
                key={t}
                aria-hidden="true"
                className={`absolute font-mono text-[12px] leading-5 tabular-nums ${t === 0 ? "" : t === 1 ? "-translate-x-full" : "-translate-x-1/2"}`}
                style={{ left: `${t * 100}%`, color: MUTED }}
              >
                {t === 0 ? "0" : t === 1 ? "1" : t}
              </span>
            ))}
          </div>
        </div>

        <div className="mt-8 grid grid-cols-1 items-baseline gap-y-3 border-t pt-6 sm:grid-cols-[192px_minmax(0,1fr)] sm:gap-x-5" style={{ borderColor: RULE }}>
          <p className="text-[14px] leading-6" style={{ color: MUTED }}>
            Calculation
          </p>
          <div>
            <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[15px] leading-6">
              <span className="flex items-baseline gap-2">
                <span aria-hidden="true" className="inline-block h-3 w-3 translate-y-px rounded-[2px]" style={{ backgroundColor: FILL.onco }} />
                <span style={{ color: MUTED }}>OncoKB</span>
                <span className="tabular-nums">0.727 × {factor}</span>
                <Was show={changed}>{r1 ? "1.00" : "0.10"}</Was>
              </span>
              <span style={{ color: MUTED }}>+</span>
              <span className="flex items-baseline gap-2">
                <span aria-hidden="true" className="inline-block h-3 w-3 translate-y-px rounded-[2px]" style={{ backgroundColor: FILL.ot }} />
                <span style={{ color: MUTED }}>OpenTargets</span>
                <span className="tabular-nums">0.273 × 0.50</span>
              </span>
              <span style={{ color: MUTED }}>=</span>
              <span>
                <span className="tabular-nums">{exact}</span>
                <span style={{ color: MUTED }}>, shown as </span>
                <span className="font-semibold tabular-nums">{st.base}</span>
              </span>
            </p>
            <p aria-hidden={!r1} className={`mt-3 text-[14px] leading-5 text-[#EB5757] ${r1 ? "" : "invisible"}`}>
              Rule 1 then caps it at 0.08, so it can&apos;t rank as an option. The hatched span is what the cap removes.
            </p>
          </div>
        </div>
      </figure>

      <section aria-label="Rules after the base score" className="flex flex-col gap-4">
        <p className="text-[15px] font-semibold leading-5 text-[#F7F8F8]">
          Then six rules run in order <span className="font-normal text-[#F7F8F8]/55">· the floor is re-applied last</span>
        </p>
        <RuleStrip r1={r1} changed={changed} still={still} />
        <p className="text-[14px] leading-5 text-[#F7F8F8]/55">
          <span className="font-semibold text-[#F7F8F8]/75">Note:</span> Weights are research defaults, not optimised on outcome data. Rule effects depend on the case, so this example stops at the base score.
        </p>
      </section>
    </div>
  );
}
