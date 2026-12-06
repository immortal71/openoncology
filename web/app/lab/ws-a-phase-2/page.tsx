import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ConceptA } from "@/components/workspace-wire/concept-a-phase-2";
import { atlasSans } from "@/lib/atlas-font";

export const metadata: Metadata = { title: "Workspace A Phase 2 | OpenOncology", robots: { index: false, follow: false } };

export default async function WorkspaceWireAPage({ searchParams }: { searchParams: Promise<{ scenario?: string; candidate?: string }> }) {
  const { scenario, candidate } = await searchParams;
  if (process.env.NODE_ENV === "production") notFound();
  return (
    <main className={`${atlasSans.variable} min-h-screen bg-white font-[family-name:var(--font-atlas)] antialiased`}>
      <ConceptA initialScenario={scenario} initialCandidate={candidate} />
    </main>
  );
}
