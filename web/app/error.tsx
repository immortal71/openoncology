"use client";

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="grid min-h-[calc(100dvh-4rem)] place-items-center bg-oo-paper px-6 text-oo-ink">
      <div className="max-w-md text-center">
        <h1 className="mb-3 text-2xl font-semibold">Something went wrong</h1>
        <p className="mb-6 text-oo-ink-2">{error.message}</p>
        <button onClick={reset} className="inline-flex h-11 items-center rounded-[8px] bg-[#25202F] px-4 text-[14px] font-medium text-[#F7F5F0] hover:bg-[#3A3446]">
          Try again
        </button>
      </div>
    </main>
  );
}
