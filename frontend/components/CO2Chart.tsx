"use client";

import { useMemo, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Point } from "@/lib/types";
import { THRESHOLDS, fmt, fmtTime } from "@/lib/status";

const RANGES = [
  { label: "1 jam", minutes: 60 },
  { label: "3 jam", minutes: 180 },
  { label: "6 jam", minutes: 360 },
];

export default function CO2Chart({ history }: { history: Point[] }) {
  const [range, setRange] = useState(180);
  const latestTime = history.at(-1)?.t;
  const startTime =
    latestTime === undefined ? undefined : latestTime - range * 60_000;

  const data = useMemo(() => {
    if (startTime === undefined || latestTime === undefined) return [];

    return history.filter(
      (point) => point.t >= startTime && point.t <= latestTime,
    );
  }, [history, startTime, latestTime]);

  if (startTime === undefined || latestTime === undefined) {
    return (
      <section className="rounded-3xl bg-paper p-6">
        <h2 className="text-base font-semibold">Riwayat CO₂ terukur GD 525</h2>
        <p className="mt-4 text-sm text-muted">Belum ada data CO₂ terukur.</p>
      </section>
    );
  }

  const yMax = Math.max(1600, ...data.map((point) => point.co2)) + 100;

  return (
    <section className="rounded-3xl bg-paper p-6 shadow-[0_1px_0_var(--color-line)]">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">Riwayat CO₂ terukur GD 525</h2>

        <div
          className="inline-flex rounded-full bg-fog p-1"
          role="group"
          aria-label="Rentang riwayat CO₂"
        >
          {RANGES.map(({ label, minutes }) => (
            <button
              key={minutes}
              type="button"
              aria-pressed={range === minutes}
              onClick={() => setRange(minutes)}
              className={`rounded-full px-3 py-1 text-sm focus-visible:outline-2 focus-visible:outline-ink ${
                range === minutes
                  ? "bg-ink text-paper"
                  : "text-muted hover:text-ink"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-4 h-72 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={data}
            margin={{ top: 8, right: 8, bottom: 0, left: -12 }}
          >
            <defs>
              <linearGradient id="co2fill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#12282b" stopOpacity={0.18} />
                <stop offset="100%" stopColor="#12282b" stopOpacity={0.02} />
              </linearGradient>
            </defs>

            <CartesianGrid
              stroke="var(--color-line)"
              strokeDasharray="3 4"
              vertical={false}
            />

            <XAxis
              dataKey="t"
              type="number"
              domain={[startTime, latestTime]}
              tickFormatter={fmtTime}
              tick={{ fontSize: 12, fill: "#587377" }}
              tickLine={false}
              axisLine={false}
              minTickGap={48}
            />

            <YAxis
              domain={[400, yMax]}
              tick={{ fontSize: 12, fill: "#587377" }}
              tickLine={false}
              axisLine={false}
              tickFormatter={(value) => fmt(Number(value))}
              width={52}
            />

            <ReferenceLine
              y={THRESHOLDS.watch}
              stroke="#c98a12"
              strokeDasharray="4 4"
            />

            <ReferenceLine
              y={THRESHOLDS.high}
              stroke="#d4492e"
              strokeWidth={1.5}
              label={{
                value: "1.000 ppm",
                position: "insideTopLeft",
                fontSize: 11,
                fill: "#d4492e",
              }}
            />

            <Tooltip
              labelFormatter={(label) => `${fmtTime(Number(label))} WIB`}
              formatter={(value) => [`${fmt(Number(value))} ppm`, "Terukur"]}
              contentStyle={{
                borderRadius: 12,
                border: "1px solid var(--color-line)",
                fontSize: 13,
              }}
            />

            <Area
              dataKey="co2"
              type="monotone"
              stroke="#12282b"
              strokeWidth={2}
              fill="url(#co2fill)"
              dot={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm text-muted">
        <span className="inline-flex items-center gap-2">
          <span className="h-0.5 w-5 bg-ink" aria-hidden="true" />
          CO₂ terukur (sensor)
        </span>
        <span>Pembacaan terakhir {fmtTime(latestTime)} WIB</span>
      </div>
    </section>
  );
}