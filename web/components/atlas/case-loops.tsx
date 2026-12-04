"use client";

import { useEffect, useRef, useState } from "react";
import gsap from "gsap";
import { ScrambleTextPlugin } from "gsap/ScrambleTextPlugin";
import { useGSAP } from "@gsap/react";
import { GAP_LABELS, type GapState, type WsCase } from "@/lib/workspace";

gsap.registerPlugin(ScrambleTextPlugin, useGSAP);

const INK = "#24212B";
const MUTED = "#625E68";
const RULE = "#E2DEE6";
const VIOLET = "#69518C";
const AMBER = "#AD7629";
const AMBER_TEXT = "#8A5A17";
const SEQUENCING = new Set(["Allele fraction (VAF)", "Read depth"]);

type Motion = { moving: boolean; paused: boolean };
type Gap = WsCase["gaps"][number];

const SHORT_FIELD: Record<string, string> = { "Allele fraction (VAF)": "VAF", "Read depth": "Read depth" };
const LABEL_TONE = "#8A8592";

function Receipt({ ws, fields, motion, inView }: { ws: WsCase; fields: Gap[]; motion: Motion; inView: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  const tl = useRef<gsap.core.Timeline | null>(null);
  const total = SEQUENCING.size * ws.variants.length;
  const supplied = total - fields.length * ws.variants.length;
  const stampTone = PILL[fields[0]?.state ?? "not_supplied"];
  const stamp = fields.length ? `${fields.map((f) => (f.item === "Allele fraction (VAF)" ? "VAF" : "depth")).join(" · ")} ${GAP_LABELS[fields[0].state].toLowerCase()}` : null;

  useGSAP(
    () => {
      const el = root.current;
      if (!motion.moving || !el) return;
      const slip = el.querySelector<HTMLElement>("[data-slip]");
      const lines = gsap.utils.toArray<HTMLElement>("[data-line]", el);
      const mark = el.querySelector<HTMLElement>("[data-stamp]");

      gsap.set(slip, { opacity: 0, y: 16 });
      gsap.set(lines, { opacity: 0, x: -6 });
      if (mark) gsap.set(mark, { opacity: 0, scale: 1.6, rotate: -12 });

      const t = gsap.timeline({ paused: true });
      t.to(slip, { opacity: 1, y: 0, duration: 0.6, ease: "power3.out" });
      t.to(lines, { opacity: 1, x: 0, duration: 0.28, stagger: 0.06, ease: "power2.out" }, "-=0.25");
      if (mark) t.to(mark, { opacity: 1, scale: 1, rotate: -4, duration: 0.32, ease: "back.out(2.4)" }, "+=0.1");
      if (slip && mark) t.to(slip, { x: 1.5, duration: 0.05, yoyo: true, repeat: 3, ease: "none" }, "<0.22");
      tl.current = t;

      return () => {
        tl.current = null;
      };
    },
    { scope: root, dependencies: [motion.moving] },
  );

  useEffect(() => {
    if (inView && tl.current && tl.current.progress() === 0) tl.current.play();
  }, [inView, motion.moving]);

  const rule = <hr className="my-3 border-0 border-t border-dashed border-[#D8D3DC]" />;
  const section = (text: string) => (
    <p data-line className="font-mono text-[11px] uppercase tracking-[0.08em]" style={{ color: LABEL_TONE }}>
      {text}
    </p>
  );

  return (
    <div ref={root} role="region" aria-label="Variant calls as received" className="pt-4 lg:w-[96%]">
      <div data-slip className="relative rounded-t-[10px] bg-white px-5 pt-5 shadow-[0_1px_2px_rgba(60,50,30,0.05),0_18px_40px_-20px_rgba(60,50,30,0.25)]">
        <div data-line className="flex items-baseline justify-between gap-4">
          <p className="text-[15px] font-semibold" style={{ color: INK }}>
            Variant file received
          </p>
          <span className="font-mono text-[12px]" style={{ color: LABEL_TONE }}>
            Example case
          </span>
        </div>
        <p data-line className="mt-1 text-[13px]" style={{ color: LABEL_TONE }}>
          {ws.title} · {ws.tumor}
        </p>
        {rule}
        {section(`Variants · ${ws.variants.length}`)}
        <dl className="mt-1 font-mono text-[13px] leading-5">
          {ws.variants.map((v) => {
            const meta = [v.classification, v.level ? `OncoKB ${v.level.code}` : null, v.targetable === null ? null : v.targetable ? "targetable" : "not targetable"].filter(Boolean);
            return (
              <div data-line key={v.key} className="py-1">
                <div className="flex justify-between gap-4">
                  <dt style={{ color: INK }}>
                    {v.gene} {v.short}
                  </dt>
                  <dd style={{ color: MUTED }}>{v.hgvs}</dd>
                </div>
                {meta.length ? (
                  <p className="text-[12px]" style={{ color: LABEL_TONE }}>
                    {meta.join(" · ")}
                  </p>
                ) : null}
              </div>
            );
          })}
        </dl>
        {rule}
        {section("Quality fields")}
        <dl className="mt-1 font-mono text-[13px] leading-5">
          {ws.variants.flatMap((v) =>
            fields.map((f) => (
              <div data-line key={`${v.key}-${f.item}`} className="flex justify-between gap-4 py-0.5">
                <dt style={{ color: INK }}>
                  {SHORT_FIELD[f.item] ?? f.item} · {v.gene}
                </dt>
                <dd style={{ color: MUTED }}>
                  <span aria-hidden="true">—</span>
                  <span className="sr-only">{GAP_LABELS[f.state]}</span>
                </dd>
              </div>
            )),
          )}
        </dl>
        {rule}
        <div data-line className="flex items-baseline justify-between gap-4 font-mono text-[13px] font-semibold" style={{ color: INK }}>
          <span>Quality fields supplied</span>
          <span>
            {supplied} of {total}
          </span>
        </div>
        {stamp ? (
          <p
            data-stamp
            aria-hidden="true"
            className="mt-3 inline-block -rotate-[4deg] rounded-[6px] border-[1.5px] px-3 py-1.5 font-mono text-[12px] uppercase tracking-[0.08em]"
            style={{ borderColor: stampTone.rule, color: stampTone.fg }}
          >
            {stamp}
          </p>
        ) : null}
        <div aria-hidden="true" className="-mx-5 mt-5 h-[7px] bg-[radial-gradient(circle_at_7px_100%,#F7F5F0_5px,transparent_5.5px)] bg-[length:14px_7px] bg-repeat-x" />
      </div>
    </div>
  );
}

const SCRAMBLE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
const DIM = 0.38;

function Audit({ label, motion, signoff, pulseRgb, children }: { label: string; motion: Motion; signoff: React.RefObject<HTMLElement | null>; pulseRgb: string; children: React.ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const tl = useRef<gsap.core.Timeline | null>(null);
  const hold = useRef(motion.paused);
  hold.current = motion.paused;

  useGSAP(
    () => {
      const el = root.current;
      if (!motion.moving || !el) return;
      const rows = gsap.utils.toArray<HTMLElement>("[data-audit-row]", el);
      const pills = rows.map((r) => r.querySelector<HTMLElement>("[data-audit-pill]")!);
      const labels = pills.map((p) => p.dataset.label ?? "");
      const blank = () => pills.forEach((p, i) => (p.textContent = "·".repeat(labels[i].length)));
      const mark = (row: HTMLElement | null) => rows.forEach((r) => r.toggleAttribute("data-reading", r === row));

      blank();
      gsap.set(rows, { opacity: DIM });
      const t = gsap.timeline({ repeat: -1, paused: hold.current, delay: 0.4 });
      rows.forEach((row, i) => {
        t.call(() => mark(row));
        t.to(row, { opacity: 1, duration: 0.2, ease: "power1.out" });
        t.to(pills[i], { duration: 0.55, ease: "none", scrambleText: { text: labels[i], chars: SCRAMBLE, speed: 0.5, revealDelay: 0.15, tweenLength: false } }, "<");
        t.to({}, { duration: 0.25 });
      });
      t.call(() => mark(null));
      if (signoff.current) {
        t.fromTo(signoff.current, { boxShadow: `0 0 0 0 rgba(${pulseRgb},0.4)` }, { boxShadow: `0 0 0 10px rgba(${pulseRgb},0)`, duration: 1.1, ease: "power2.out" });
      }
      t.to({}, { duration: 2 });
      t.to(rows, { opacity: DIM, duration: 0.4, ease: "power1.inOut" });
      t.call(blank);
      tl.current = t;

      return () => {
        tl.current = null;
        mark(null);
        pills.forEach((p, i) => (p.textContent = labels[i]));
      };
    },
    { scope: root, dependencies: [motion.moving, pulseRgb] },
  );

  useEffect(() => {
    tl.current?.paused(motion.paused);
  }, [motion.paused, motion.moving]);

  return (
    <div ref={root} role="region" aria-label={label} className="pt-3">
      {children}
    </div>
  );
}

type Tone = GapState | "in_file" | "recorded" | "handled" | "flagged" | "not_recorded_review" | "pending" | "reviewed";

const PILL: Record<Tone, { fg: string; bg: string; rule: string; label?: string }> = {
  in_file: { fg: VIOLET, bg: "rgba(105,81,140,0.12)", rule: VIOLET, label: "In file" },
  recorded: { fg: VIOLET, bg: "rgba(105,81,140,0.12)", rule: VIOLET, label: "Recorded" },
  handled: { fg: "#24634B", bg: "rgba(36,99,75,0.11)", rule: "#24634B", label: "Handled" },
  flagged: { fg: AMBER_TEXT, bg: "rgba(173,118,41,0.13)", rule: AMBER, label: "Flagged" },
  not_supplied: { fg: AMBER_TEXT, bg: "rgba(173,118,41,0.13)", rule: AMBER },
  not_assessed: { fg: MUTED, bg: "rgba(98,94,104,0.12)", rule: "#9C97A3" },
  not_recorded: { fg: MUTED, bg: "rgba(98,94,104,0.12)", rule: "#9C97A3" },
  lookup_failed: { fg: "#A2483A", bg: "rgba(201,119,106,0.14)", rule: "#C9776A" },
  not_recorded_review: { fg: MUTED, bg: "rgba(98,94,104,0.12)", rule: "#9C97A3", label: "Not recorded" },
  pending: { fg: AMBER_TEXT, bg: "rgba(173,118,41,0.13)", rule: AMBER, label: "Waiting" },
  reviewed: { fg: VIOLET, bg: "rgba(105,81,140,0.12)", rule: VIOLET, label: "Reviewed" },
};

function Pill({ tone, audit = false }: { tone: Tone; audit?: boolean }) {
  const p = PILL[tone];
  const text = p.label ?? GAP_LABELS[tone as GapState];
  return (
    <span className="inline-flex h-5 items-center whitespace-nowrap rounded-full px-2.5 font-mono text-[11px] uppercase leading-none tracking-[0.06em]" style={{ color: p.fg, background: p.bg }}>
      {audit ? (
        <>
          <span className="sr-only">{text}</span>
          <span aria-hidden="true" data-audit-pill="" data-label={text.toUpperCase()}>
            {text}
          </span>
        </>
      ) : (
        text
      )}
    </span>
  );
}

function HumanTag({ reviewed, tagRef }: { reviewed: boolean | null; tagRef?: React.Ref<HTMLSpanElement> }) {
  return (
    <span ref={tagRef} className="inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-[5px] border border-[#24212B]/70 bg-white px-2 font-mono text-[11px] font-medium uppercase leading-none tracking-[0.06em] text-[#24212B]">
      <span aria-hidden="true" className="h-[7px] w-[7px] rounded-full" style={{ background: reviewed === null ? MUTED : reviewed ? VIOLET : AMBER }} />
      {reviewed === null ? "Not recorded" : reviewed ? "Reviewed" : "Pending"}
    </span>
  );
}

function Row({ tone, title, comment, tag, audit = false }: { tone: Tone; title: React.ReactNode; comment: string; tag?: React.ReactNode; audit?: boolean }) {
  return (
    <div data-audit-row={audit ? "" : undefined} className={`group grid grid-cols-1 gap-1 pb-3 font-mono text-[13px] leading-[20px] sm:grid-cols-[112px_minmax(0,1fr)] sm:items-center sm:gap-3 ${audit ? "sm:min-h-[58px] sm:py-1.5" : "sm:pb-1.5"}`}>
      <span className="flex justify-start sm:justify-end">
        {tag ?? <Pill tone={tone} audit={audit} />}
      </span>
      <div
        className={`min-w-0 rounded-[8px] border-l-2 px-3.5 py-1.5 transition-[background-color] duration-300 ${tone === "handled" ? "group-data-[reading]:bg-[#24634B]/[0.07]" : tone === "flagged" ? "group-data-[reading]:bg-[#AD7629]/[0.08]" : "group-data-[reading]:bg-[#69518C]/[0.07]"}`}
        style={{ borderLeftColor: tag ? INK : PILL[tone].rule }}
      >
        <p className="break-words" style={{ color: INK }}>
          {title}
        </p>
        <p className="break-words" style={{ color: "#8A8592" }}>
          {"// "}{comment}
        </p>
      </div>
    </div>
  );
}

function Panel({ id, title, meta, className, children, footer }: { id: string; title: string; meta?: string; className: string; children: React.ReactNode; footer?: React.ReactNode }) {
  return (
    <div className={`min-w-0 ${className}`}>
      <div className="flex items-baseline justify-between gap-4 border-b pb-2.5" style={{ borderColor: RULE }}>
        <h4 id={id} className="scroll-mt-[104px] font-mono text-[12px] font-normal uppercase tracking-[0.06em] text-[#5B5566]">
          {title}
        </h4>
        {meta ? <span className="whitespace-nowrap font-mono text-[12px] text-[#5B5566]">{meta}</span> : null}
      </div>
      {children}
      {footer}
    </div>
  );
}

export function CaseLoops({ ws }: { ws: WsCase }) {
  const box = useRef<HTMLDivElement>(null);
  const sign = useRef<HTMLSpanElement>(null);
  const [mounted, setMounted] = useState(false);
  const [reduce, setReduce] = useState(false);
  const [inView, setInView] = useState(false);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduce(mq.matches);
    sync();
    setMounted(true);
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setInView(e.isIntersecting), { threshold: 0 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  const moving = mounted && !reduce;
  const motion: Motion = { moving, paused: paused || !inView };
  const pulseRgb = ws.reviewed === null ? "98,94,104" : ws.reviewed ? "105,81,140" : "173,118,41";
  const fields = ws.gaps.filter((g) => SEQUENCING.has(g.item));
  const lead = ws.lead;
  const matched = lead ? ws.candidates.filter((c) => c.approval.approved && c.matched.some((term) => term.toUpperCase() === lead.name.toUpperCase())) : [];
  const sources = [...new Set(matched.flatMap((c) => c.sources.map((source) => source.split(" ")[0])))];
  const nearTie = ws.nearTies.find((tie) => matched.some((c) => c.name === tie.above) && matched.some((c) => c.name === tie.name));
  const above = nearTie ? matched.find((c) => c.name === nearTie.above) : null;
  const below = nearTie ? matched.find((c) => c.name === nearTie.name) : null;
  const milestones: { title: string; comment: string; tone: "recorded" | "handled" | "flagged" }[] = [
    { title: "Variant calls received", comment: ws.variants.map((v) => v.name).join(" · "), tone: "recorded" },
    ...(lead ? [{ title: "Matched alteration identified", comment: lead.name, tone: "handled" as const }] : []),
    ...(lead?.level ? [{ title: "Evidence level displayed", comment: `OncoKB Level ${lead.level.code} for ${lead.name}`, tone: "recorded" as const }] : []),
    ...(sources.length ? [{ title: "Sources listed", comment: sources.join(" · "), tone: "recorded" as const }] : []),
    ...(matched.length ? [{ title: "Candidate shortlist ranked", comment: matched.map((c) => c.name).join(" · "), tone: "handled" as const }] : []),
    ...(above?.score != null && below?.score != null ? [{ title: "Near-tie flagged", comment: `${above.name} ${above.score.toFixed(2)} · ${below.name} ${below.score.toFixed(2)}`, tone: "flagged" as const }] : []),
  ];

  return (
    <div ref={box} className="mt-16">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h3 className="text-balance text-[22px] font-semibold leading-[1.25] tracking-[-0.02em] text-[#24212B]">From variant calls to oncologist review</h3>
          <p className="mt-1.5 text-[15px] text-[#4A4652]">
            Example · {ws.title} · {ws.tumor}
          </p>
        </div>
        {moving ? (
          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            aria-pressed={paused}
            aria-label={paused ? "Play animation" : "Pause animation"}
            className="inline-flex h-10 w-10 items-center justify-center rounded-[8px] text-[#24212B] transition-colors duration-150 hover:bg-[#EAE6EE] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#69518C]"
          >
            <svg aria-hidden="true" viewBox="0 0 12 12" className="h-4 w-4">
              {paused ? <path d="M3 1.75v8.5L10 6z" fill="currentColor" /> : <path d="M3 2h2v8H3zM7 2h2v8H7z" fill="currentColor" />}
            </svg>
          </button>
        ) : null}
      </div>

      <div className="mt-9 grid grid-cols-12 items-start gap-y-12 lg:gap-x-0">
        <Panel id="labs" title="Variant calls, as received" meta={`${ws.variants.length} variants in the file`} className="col-span-12 lg:col-span-5 lg:pr-8">
          <Receipt ws={ws} fields={fields} motion={motion} inView={inView} />
        </Panel>

        <Panel
          id="hospitals"
          title="Before any treatment decision"
          className="col-span-12 lg:col-span-7 lg:border-l lg:border-[#E2DEE6] lg:pl-8"
          footer={
            <div className="border-t pt-3" style={{ borderColor: RULE }}>
              <p className="mb-3 text-[12px] leading-5 text-[#625E68] sm:pl-[124px]">Clinical context and source records still need verification.</p>
              <Row tone={ws.reviewed === null ? "not_recorded_review" : ws.reviewed ? "reviewed" : "pending"} title="Oncologist sign-off" comment={ws.reviewed === null ? "no sign-off stored · oncologist review required" : ws.reviewed ? "checked by an oncologist" : "awaiting oncologist review"} tag={<HumanTag reviewed={ws.reviewed} tagRef={sign} />} />
            </div>
          }
        >
          <Audit label="Recorded case milestones before clinical review" motion={motion} signoff={sign} pulseRgb={pulseRgb}>
            {milestones.map((milestone) => (
              <Row key={milestone.title} audit tone={milestone.tone} title={milestone.title} comment={milestone.comment} />
            ))}
          </Audit>
        </Panel>
      </div>
    </div>
  );
}
