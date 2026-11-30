"use client";

import { useMemo } from "react";
import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import type { GruPrediction } from "@/lib/types";
import { fmt, fmtTime } from "@/lib/status";

type HistoryRow = { t: number; deviceA?: number; deviceB?: number };

export default function GruHistoryChart({ predictions }: { predictions: GruPrediction[] }) {
  const rows = useMemo(() => {
    // Gabungkan dua perangkat dengan target_ts yang sama, tanpa mencampur prediksi.
    const grouped = new Map<number, HistoryRow>();
    for (const prediction of predictions) {
      const t = Date.parse(prediction.target_ts);
      if (!Number.isFinite(t) || !Number.isFinite(prediction.co2_ppm)) continue;
      if (prediction.device_id !== "esp32_gd525" && prediction.device_id !== "esp32_gd525_02") continue;
      const row = grouped.get(t) ?? { t };
      if (prediction.device_id === "esp32_gd525") row.deviceA = prediction.co2_ppm;
      else row.deviceB = prediction.co2_ppm;
      grouped.set(t, row);
    }
    return [...grouped.values()].sort((a, b) => a.t - b.t);
  }, [predictions]);

  if (!rows.length) {
    return (
      <p className="mt-4 rounded-2xl bg-fog px-4 py-8 text-center text-sm text-muted">
        Belum ada riwayat prediksi GRU yang dapat ditampilkan.
      </p>
    );
  }

  return (
    <>
      <div className="mt-4 h-64 w-full" role="img" aria-label="Grafik riwayat prediksi GRU t+15 untuk dua ESP32">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 6, right: 12, bottom: 0, left: -14 }}>
            <CartesianGrid stroke="var(--color-line)" strokeDasharray="3 4" vertical={false} />
            <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]}
              tickFormatter={fmtTime} tickLine={false} axisLine={false} minTickGap={44}
              tick={{ fontSize: 12, fill: "#587377" }} />
            <YAxis domain={["auto", "auto"]} width={55} tickFormatter={(value) => fmt(Number(value))}
              tick={{ fontSize: 12, fill: "#587377" }} tickLine={false} axisLine={false} />
            <Tooltip labelFormatter={(label) => `${fmtTime(Number(label))} WIB (target)`}
              formatter={(value, name) => [
                `${fmt(Number(value))} ppm`,
                name === "deviceA" ? "ESP32 pertama" : "ESP32 kedua",
              ]}
              contentStyle={{ borderRadius: 12, border: "1px solid var(--color-line)", fontSize: 13 }} />
            <Line type="monotone" dataKey="deviceA" name="deviceA" stroke="#12282b"
              strokeWidth={2.5} dot={false} isAnimationActive={false} connectNulls={false} />
            <Line type="monotone" dataKey="deviceB" name="deviceB" stroke="#c98a12"
              strokeWidth={2.5} dot={false} isAnimationActive={false} connectNulls={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-xs text-muted">
        <span className="inline-flex items-center gap-2"><span className="h-0.5 w-5 bg-ink" /> ESP32 pertama</span>
        <span className="inline-flex items-center gap-2"><span className="h-0.5 w-5 bg-watch" /> ESP32 kedua</span>
      </div>
    </>
  );
}
