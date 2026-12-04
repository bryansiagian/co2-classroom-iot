"use client";

import { useEffect, useState } from "react";
import { Droplets, Thermometer, Users, Wind } from "lucide-react";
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
        if (alive) {
          setData(d);
          setError(null);
        }
      } catch (e) {
        if (alive) {
          setError(e instanceof Error ? e.message : "Gagal memuat data");
        }
      }
    };

    load();
    const id = setInterval(load, REFRESH_MS);

    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);

  useEffect(() => {
    if (!isLive) return;

    let alive = true;

    async function refresh() {
      try {
        const predictions = await getGruLatest(AbortSignal.timeout(10_000));
        if (alive) {
          setLatestGru({ predictions, error: null });
        }
      } catch (reason) {
        const message =
          reason instanceof Error ? reason.message : "Gagal menghubungi API GRU";
        if (alive) {
          setLatestGru({ predictions: [], error: message });
        }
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

  const forecast = predictions.find(
    (item) =>
      item.device_id === deviceId &&
      item.stale === false &&
      item.horizon_minutes === 15 &&
      Number.isFinite(item.co2_ppm) &&
      Number.isFinite(Date.parse(item.target_ts))
  );

  const cur = data?.current;
  const hasTemp = cur ? Number.isFinite(cur.tempIn) : false;
  const hasHum = cur ? Number.isFinite(cur.humIn) : false;
  const stale = data ? Date.now() - data.updatedAt > 60_000 : false;

  return (
    <main className="mx-auto max-w-6xl px-4 py-6 sm:px-8 sm:py-10">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <span className="grid size-14 shrink-0 place-items-center rounded-2xl bg-ink text-paper">
            <Wind className="size-7" strokeWidth={2.2} aria-hidden />
          </span>
          <div>
            <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">
              Udara kelas GD 525
            </h1>
            <p className="mt-1 text-base text-muted">
              Pemantauan CO₂ dan perbandingan prediksi GRU dengan baseline
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-base text-muted">
          <span className="inline-flex items-center gap-2 rounded-full bg-paper px-4 py-2 font-medium text-ink ring-1 ring-line/60">
            <span
              className={`size-2.5 rounded-full ${error ? "bg-high" : "bg-good live-dot"
                }`}
            />
            {error ? "Terputus" : isLive ? "Data langsung" : "Data simulasi"}
          </span>
          {data && <span>Diperbarui {fmtTime(data.updatedAt)} WIB</span>}
        </div>
      </header>

      {error && (
        <p role="alert" className="mt-5 rounded-2xl bg-[#f6d9d1] p-4 text-base">
          {error}. Periksa apakah backend berjalan dan NEXT_PUBLIC_API_URL benar.
        </p>
      )}

      {!error && stale && (
        <p role="status" className="mt-5 rounded-2xl bg-[#fbeccb] p-4 text-base">
          Data terakhir diperbarui lebih dari 1 menit lalu. Nilai yang tampil
          mungkin sudah tidak terkini.
        </p>
      )}

      {!data ? (
        <p className="mt-16 text-center text-lg text-muted">Memuat data sensor…</p>
      ) : (
        <div className="mt-8 space-y-6">
          <div className="grid gap-6 lg:grid-cols-[1.2fr_1fr]">
            <Gauge
              current={data.current.co2}
              simulatedPrediction={isLive ? undefined : data.forecast.at(-1)?.co2}
            >
              {isLive && (
                <div className="mt-6 border-t border-line pt-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <h3 className="text-lg font-semibold">Prediksi GRU t+15</h3>

                    <label className="flex items-center gap-2 text-base text-muted">
                      Perangkat
                      <select
                        value={deviceId}
                        onChange={(event) => setDeviceId(event.target.value)}
                        className="min-h-10 rounded-xl border border-line bg-white px-3 py-1.5 text-base text-ink focus-visible:outline-2 focus-visible:outline-ink"
                      >
                        {GRU_DEVICES.map((device) => (
                          <option key={device.id} value={device.id}>
                            {device.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  <div
                    className="mt-3 flex flex-wrap items-baseline gap-x-4 gap-y-1"
                    aria-live="polite"
                  >
                    {forecast ? (
                      <>
                        <p className="text-4xl font-bold tabular-nums">
                          {fmt(forecast.co2_ppm)}{" "}
                          <span className="text-xl font-medium text-muted">ppm</span>
                        </p>
                        <p className="text-base text-muted">
                          Target {fmtTime(Date.parse(forecast.target_ts))} WIB ·{" "}
                          {formatGruProfile(forecast.profile)}
                        </p>
                      </>
                    ) : (
                      <p className="text-base text-muted">
                        {gruLoading
                          ? "Memuat prediksi GRU…"
                          : "Prediksi GRU belum tersedia"}
                      </p>
                    )}
                  </div>
                </div>
              )}
            </Gauge>

            <RecommendationCard rec={data.recommendation} simulated={!isLive} />
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <StatTile
              icon={Thermometer}
              label="Suhu"
              value={hasTemp ? fmt1(data.current.tempIn) : "Tidak tersedia"}
              unit={hasTemp ? "°C" : undefined}
              hint={hasTemp ? "Suhu di dalam ruangan" : "Sensor suhu tidak mengirim data"}
              accent="var(--color-high)"
            />

            <StatTile
              icon={Droplets}
              label="Kelembapan"
              value={hasHum ? fmt(data.current.humIn) : "Tidak tersedia"}
              unit={hasHum ? "%" : undefined}
              hint={hasHum ? "Kelembapan relatif ruangan" : "Sensor kelembapan tidak mengirim data"}
              accent="#2b7a9b"
            />

            <StatTile
              icon={Users}
              label="Okupansi"
              value={data.current.occupied ? "Ada orang" : "Kosong"}
              hint="Terdeteksi sensor gerak (PIR)"
              accent="var(--color-good)"
            />
          </div>

          <GRUSection
            latest={predictions}
            latestError={latestGru?.error ?? null}
            loading={gruLoading}
          />

          <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
            <CO2Chart history={data.history} forecast={data.forecast} />
            <EventList events={data.events} />
          </div>
        </div>
      )}

      <footer className="mt-12 text-base text-ink/70">
        Ambang utama 1.000 ppm. Rekomendasi ventilasi bersifat saran, bukan kontrol otomatis.
      </footer>
    </main>
  );
}