import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ConceptA } from "@/components/workspace-wire/concept-a";
import { atlasSans } from "@/lib/atlas-font";

export const metadata: Metadata = { title: "Workspace wireframe A | OpenOncology", robots: { index: false, follow: false } };

export default function WorkspaceWireAPage() {
  if (process.env.NODE_ENV === "production") notFound();
  return (
    <main className={`${atlasSans.variable} min-h-screen bg-white font-[family-name:var(--font-atlas)] antialiased`}>
      <ConceptA />
    </main>
  );
}
