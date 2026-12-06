import { variantMeasurements, type WsVariant } from "@/lib/workspace";

export function VariantMeasurements({ variant }: { variant: WsVariant }) {
  const rows = variantMeasurements(variant);
  if (!rows.length) return null;
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer font-medium">Sequencing details for {variant.name}</summary>
      <dl className="mt-2 space-y-1">
        {rows.map(({ label, value, href }) => (
          <div key={label} className="flex flex-wrap justify-between gap-x-2">
            <dt>{label}</dt>
            <dd className="break-all font-mono">{href
              ? <a href={href} className="underline" target="_blank" rel="noreferrer">{value}</a>
              : value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
