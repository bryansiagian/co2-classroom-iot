import type { LucideIcon } from "lucide-react";

export default function StatTile({
  icon: Icon,
  label,
  value,
  unit,
  hint,
  accent = "var(--color-good)",
}: {
  icon: LucideIcon;
  label: string;
  value: string;
  unit?: string;
  hint: string;
  accent?: string;
}) {
  return (
    <div className="flex items-center gap-4 rounded-3xl bg-paper p-5 shadow-[0_1px_0_var(--color-line)] ring-1 ring-line/60">
      <span
        className="grid size-14 shrink-0 place-items-center rounded-2xl"
        style={{
          background: `color-mix(in srgb, ${accent} 16%, white)`,
          color: accent,
        }}
      >
        <Icon className="size-7" strokeWidth={2.2} aria-hidden />
      </span>
      <div className="min-w-0">
        <div className="text-base font-medium text-muted">{label}</div>
        <div className="mt-0.5 flex flex-wrap items-baseline gap-x-1.5">
          <span className="text-3xl font-bold tabular-nums leading-tight">{value}</span>
          {unit && <span className="text-lg font-medium text-muted">{unit}</span>}
        </div>
        <div className="mt-0.5 text-[15px] leading-snug text-muted">{hint}</div>
      </div>
    </div>
  );
}