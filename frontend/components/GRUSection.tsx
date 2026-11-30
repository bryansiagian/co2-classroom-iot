"use client";

import { useEffect, useState } from "react";
import { Activity, Clock3, Radio } from "lucide-react";
import { getGruHistory, getGruLatest, isLive } from "@/lib/api";
import { fmt, fmtTime } from "@/lib/status";
import type { GruPrediction } from "@/lib/types";
import GruHistoryChart from "./GruHistoryChart";

const REFRESH_MS = 60_000;
const DEVICES = [
  { id: "esp32_gd525", name: "ESP32 pertama" },
  { id: "esp32_gd525_02", name: "ESP32 kedua" },
] as const;

const errorMessage = (reason: unknown) =>
  reason instanceof Error ? reason.message : "Gagal menghubungi API GRU";

export default function GRUSection() {
  const [latest, setLatest] = useState<GruPrediction[]>([]);
  const [history, setHistory] = useState<GruPrediction[]>([]);
  const [latestError, setLatestError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;

    async function refresh() {
      // Dua request independen: riwayat gagal tidak menyembunyikan kartu terbaru.
      const [head, rows] = await Promise.allSettled([getGruLatest(), getGruHistory()]);
      if (!alive) return;

      if (head.status === "fulfilled") {
        setLatest(head.value);
        setLatestError(null);
      } else {
        setLatest([]);
        setLatestError(errorMessage(head.reason));
      }

      if (rows.status === "fulfilled") {
        setHistory(rows.value);
        setHistoryError(null);
      } else {
        setHistory([]);
        setHistoryError(errorMessage(rows.reason));
      }
      setLoading(false);
    }

    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <section className="rounded-3xl bg-paper p-5 shadow-[0_1px_0_var(--color-line)] sm:p-6"
      aria-labelledby="gru-shadow-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="inline-flex items-center gap-2 text-sm font-medium text-muted">
            <Activity className="size-4" aria-hidden /> Eksperimen prediksi
          </div>
          <h2 id="gru-shadow-title" className="mt-1 text-xl font-bold tracking-tight">
            Prediksi GRU per perangkat
          </h2>
          <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted">
            Satu prediksi konsentrasi CO₂ tepat 15 menit ke depan untuk setiap ESP32.
            GRU berjalan dalam mode shadow dan belum mengendalikan rekomendasi atau LED.
          </p>
        </div>
        <span className="rounded-full bg-fog px-3 py-1 text-xs font-semibold text-ink">
          GRU shadow · t+15
        </span>
      </div>

      {!isLive && (
        <p className="mt-5 rounded-xl bg-fog px-4 py-3 text-sm text-muted" role="status">
          Mode simulasi. Prediksi GRU nyata tidak dibuat-buat; isi NEXT_PUBLIC_API_URL untuk
          menghubungkan dashboard dengan H200.
        </p>
      )}

      {latestError && isLive && (
        <p className="mt-5 rounded-xl bg-[#f6d9d1] px-4 py-3 text-sm" role="alert">
          API prediksi GRU tidak tersedia: {latestError}
        </p>
      )}

      <div className="mt-5 grid gap-3 md:grid-cols-2" aria-live="polite">
        {DEVICES.map((device) => {
          const prediction = isLive && !latestError
            ? latest.find((item) => item.device_id === device.id)
            : undefined;
          const available = Boolean(prediction);
          const stale = Boolean(prediction?.stale);
          return (
            <article key={device.id} className="rounded-2xl border border-line bg-white p-4 sm:p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold">{device.name}</h3>
                  <p className="mt-0.5 text-xs text-muted">{device.id}</p>
                </div>
                <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
                  available && !stale ? "bg-[#dcefe7] text-[#206c51]" : "bg-fog text-muted"
                }`}>
                  <Radio className="size-3" aria-hidden />
                  {loading ? "Memuat" : !available ? "Tidak tersedia" : stale ? "Data terlambat" : "Data terbaru"}
                </span>
              </div>
              <p className="mt-5 text-3xl font-bold tabular-nums tracking-tight sm:text-4xl">
                {prediction ? fmt(prediction.co2_ppm) : "—"}
                <span className="ml-2 text-base font-medium text-muted">ppm</span>
              </p>
              <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-xs text-muted">
                <span className="inline-flex items-center gap-1.5">
                  <Clock3 className="size-3.5" aria-hidden />
                  Target {prediction ? `${fmtTime(Date.parse(prediction.target_ts))} WIB` : "—"}
                </span>
                <span>{prediction ? (prediction.profile === "co2_only" ? "GRU CO₂-only" : "GRU multivariat") : "Model belum tersedia"}</span>
              </div>
              {prediction && (
                <p className="mt-3 text-xs text-muted">
                  Data input terakhir: {fmtTime(Date.parse(prediction.last_observed_co2_ts))} WIB
                  {stale ? " · Hasil tidak boleh dianggap prediksi terkini." : ""}
                </p>
              )}
            </article>
          );
        })}
      </div>

      <div className="mt-6 border-t border-line pt-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-base font-semibold">Riwayat prediksi GRU</h3>
          <p className="text-xs text-muted">Target t+15 · dibuat dalam 3 jam terakhir</p>
        </div>
        {historyError && isLive && (
          <p className="mt-3 text-sm text-high" role="alert">Riwayat tidak dapat dimuat: {historyError}</p>
        )}
        <GruHistoryChart predictions={history} />
        <p className="mt-3 text-xs leading-relaxed text-muted">
          Setiap titik adalah satu hasil prediksi yang dibuat 15 menit sebelum waktu target,
          bukan pengukuran CO₂ aktual. Grafik ini tidak menunjukkan 15 langkah prediksi
          terpisah dan tidak digunakan untuk keputusan LED.
        </p>
      </div>
    </section>
  );
}
