import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Hero3d } from "@/components/atlas/hero-3d";
import type { Look } from "@/components/atlas/hero-3d-scene";
import { atlasSans } from "@/lib/atlas-font";
import { DEMO_REPURPOSING, DEMO_RESULTS } from "@/lib/demo-data";
import { buildCase } from "@/lib/workspace";

export const metadata: Metadata = { title: "Hero 3D | OpenOncology", robots: { index: false, follow: false } };

const LOOKS: Look[] = ["lavender", "ink", "duotone", "night"];

export default async function Hero3dPage({ searchParams }: { searchParams: Promise<{ look?: string; box?: string; threads?: string; lens?: string }> }) {
  const sp = await searchParams;
  const q = sp.look;
  const box = sp.box === "1";
  const threads = sp.threads !== "0";
  const lens = sp.lens !== "0";
  const look: Look = LOOKS.find((l) => l === q) ?? "lavender";
  const dark = look === "night";
  if (process.env.NODE_ENV === "production") notFound();
  const ws = buildCase(DEMO_RESULTS, DEMO_REPURPOSING.candidates, { demo: true });
  const list = ws.candidates.filter((c) => c.tier === "fda_approved");
  return (
    <main className={`${atlasSans.variable} min-h-screen ${dark ? "bg-[#25202F]" : "bg-[#F7F5F0]"} font-[family-name:var(--font-atlas)] antialiased`}>
      <section className="py-24">
        <div className="mx-auto w-full max-w-[1280px] px-10">
          <div className="grid grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] items-center gap-16">
            <div className="max-w-[390px]">
              <h2 className={`text-[32px] font-semibold leading-[1.12] tracking-[-0.03em] ${dark ? "text-[#F2EFF7]" : "text-[#24212B]"}`}>Why did Sotorasib rank first?</h2>
              <p className={`mt-5 text-[16px] leading-7 ${dark ? "text-[#A59FB3]" : "text-[#625E68]"}`}>In the KRAS G12C demo case, two candidates rank closely. Select a candidate to see the evidence behind its score.</p>
              <Link href="/lab/results" className={`mt-6 inline-block text-sm font-medium underline underline-offset-4 ${dark ? "text-[#DCD2F7]" : "text-[#5B4381]"}`}>Explore the demo case →</Link>
            </div>
            <Hero3d look={look} box={box} threads={threads} lens={lens} data={{ ws, list, caseHref: "/lab/results" }} />
          </div>
        </div>
      </section>
    </main>
  );
}
