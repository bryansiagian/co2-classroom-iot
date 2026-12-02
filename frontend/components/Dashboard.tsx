"use client";

import { useEffect, useState } from "react";
import { DoorOpen, Droplets, Thermometer, Trees } from "lucide-react";
import { getDashboard, getGruLatest, isLive } from "@/lib/api";
import { formatGruProfile, GRU_DEVICES, GRU_REFRESH_MS } from "@/lib/gru";
import type { Dashboard as Data, GruPrediction } from "@/lib/types";
import { fmt, fmt1, fmtTime } from "@/lib/status";
import Gauge from "./Gauge";
import RecommendationCard from "./RecommendationCard";
import StatTile from "./StatTile";
import CO2Chart from "./CO2Chart";
import GRUSection from "./GRUSection";
import EventList from "./EventList";

const REFRESH_MS = 5000;

type LatestGru = { predictions: GruPrediction[]; error: string | null };

export default function Dashboard() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [latestGru, setLatestGru] = useState<LatestGru | null>(null);
  const [deviceId, setDeviceId] = useState<string>(GRU_DEVICES[0].id);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const d = await getDashboard();
        if (alive) { setData(d); setError(null); }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "Gagal memuat data");
      }
    };
    load();
    const id = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(id); };
  }, []);

  useEffect(() => {
    if (!isLive) return;
    let alive = true;

    async function refresh() {
      try {
        const predictions = await getGruLatest(AbortSignal.timeout(10_000));
        if (alive) setLatestGru({ predictions, error: null });
      } catch (reason) {
        const message = reason instanceof Error ? reason.message : "Gagal menghubungi API GRU";
        if (alive) setLatestGru({ predictions: [], error: message });
      }
    }

    void refresh();
    const timer = window.setInterval(() => void refresh(), GRU_REFRESH_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const predictions = latestGru?.predictions ?? [];
  const gruLoading = isLive && latestGru === null;
  const forecast = predictions.find((item) => item.device_id === deviceId && item.stale === false
    && item.horizon_minutes === 15 && Number.isFinite(item.co2_ppm) && Number.isFinite(Date.parse(item.target_ts)));

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Udara kelas GD 525</h1>
          <p className="mt-1 text-muted">Pemantauan CO₂ dan perbandingan prediksi GRU dengan baseline</p>
        </div>
        <div className="flex items-center gap-3 text-sm text-muted">
          <span className="inline-flex items-center gap-2 rounded-full bg-paper px-3 py-1.5">
            <span className={`size-2 rounded-full ${error ? "bg-high" : "bg-good live-dot"}`} />
            {error ? "Terputus" : isLive ? "Data langsung" : "Data simulasi"}
          </span>
          {data && <span>Diperbarui {fmtTime(data.updatedAt)} WIB</span>}
        </div>
      </header>

      {error && (
        <p role="alert" className="mt-4 rounded-2xl bg-[#f6d9d1] p-4 text-sm">
          {error}. Periksa apakah backend berjalan dan NEXT_PUBLIC_API_URL benar.
        </p>
      )}

      {!data ? (
        <p className="mt-16 text-center text-muted">Memuat data sensor…</p>
      ) : (
        <div className="mt-6 space-y-4">
          <div className="grid gap-4 lg:grid-cols-[1.2fr_1fr]">
            <Gauge current={data.current.co2} simulatedPrediction={isLive ? undefined : data.forecast.at(-1)?.co2}>
              {isLive && (
                <div className="mt-5 border-t border-line pt-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold">Prediksi GRU t+15</h3>
                    <label className="flex items-center gap-2 text-sm text-muted">
                      Perangkat
                      <select value={deviceId} onChange={(event) => setDeviceId(event.target.value)}
                        className="rounded-lg border border-line bg-white px-2 py-1 text-sm text-ink focus-visible:outline-2 focus-visible:outline-ink">
                        {GRU_DEVICES.map((device) => (
                          <option key={device.id} value={device.id}>{device.name}</option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1" aria-live="polite">
                    {forecast ? (
                      <>
                        <p className="text-2xl font-semibold tabular-nums">{fmt(forecast.co2_ppm)} ppm</p>
                        <p className="text-sm text-muted">
                          Target {fmtTime(Date.parse(forecast.target_ts))} WIB · {formatGruProfile(forecast.profile)}
                        </p>
                      </>
                    ) : (
                      <p className="text-sm text-muted">
                        {gruLoading ? "Memuat prediksi GRU…" : "Prediksi GRU belum tersedia"}
                      </p>
                    )}
                  </div>
                </div>
              )}
            </Gauge>
            <RecommendationCard rec={data.recommendation} simulated={!isLive} />
          </div>

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatTile icon={Thermometer} label="Suhu dalam" value={`${fmt1(data.current.tempIn)} °C`}
              hint={`${fmt1(data.current.tempIn - data.current.tempOut)} °C lebih hangat dari luar`} />
            <StatTile icon={Droplets} label="Kelembapan dalam" value={`${fmt(data.current.humIn)}%`}
              hint="Dari sensor DHT22 dalam ruangan" />
            <StatTile icon={Trees} label="Suhu luar" value={`${fmt1(data.current.tempOut)} °C`}
              hint={`Kelembapan luar ${fmt(data.current.humOut)}%`} />
            <StatTile icon={DoorOpen} label="Okupansi" value={data.current.occupied ? "Ada orang" : "Kosong"}
              hint="Terdeteksi sensor PIR" />
          </div>

          <GRUSection latest={predictions} latestError={latestGru?.error ?? null} loading={gruLoading} />

          <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
            <CO2Chart history={data.history} forecast={data.forecast} />
            <EventList events={data.events} />
          </div>
        </div>
      )}

      <footer className="mt-10 text-sm text-muted">
        Ambang utama 1.000 ppm. Rekomendasi ventilasi bersifat saran, bukan kontrol otomatis.
      </footer>
    </main>
  );
}
