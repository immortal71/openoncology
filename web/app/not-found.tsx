import Link from "next/link";

export default function NotFound() {
  return (
    <main className="grid min-h-[calc(100dvh-4rem)] place-items-center bg-oo-paper px-6 text-oo-ink">
      <div className="text-center">
        <h1 className="mb-2 text-4xl font-semibold">404</h1>
        <p className="mb-6 text-oo-ink-2">Page not found</p>
        <Link href="/" className="inline-flex h-11 items-center rounded-[8px] bg-[#25202F] px-4 text-[14px] font-medium text-[#F7F5F0] hover:bg-[#3A3446]">
          Back to home
        </Link>
      </div>
    </main>
  );
}
