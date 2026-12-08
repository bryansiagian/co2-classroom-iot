"use client";

import { useEffect, useState } from "react";
import { Droplets, Thermometer, Users, Wind } from "lucide-react";
import { getDashboard, getGruLatest, isLive } from "@/lib/api";
import { formatGruProfile, GRU_DEVICES, GRU_REFRESH_MS } from "@/lib/gru";
import { fmt, fmt1, fmtTime } from "@/lib/status";
import type { Dashboard as Data, GruPrediction } from "@/lib/types";
import CO2Chart from "./CO2Chart";
import EventList from "./EventList";
import Gauge from "./Gauge";
import GRUSection from "./GRUSection";
import RecommendationCard from "./RecommendationCard";
import StatTile from "./StatTile";

const REFRESH_MS = 5000;

type LatestGru = {
  predictions: GruPrediction[];
  error: string | null;
};

export default function Dashboard() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [latestGru, setLatestGru] = useState<LatestGru | null>(null);
  const [deviceId, setDeviceId] = useState<string>(GRU_DEVICES[0].id);

  useEffect(() => {
    let alive = true;

    async function load() {
      try {
        const dashboard = await getDashboard();

        if (alive) {
          setData(dashboard);
          setError(null);
        }
      } catch (reason) {
        if (alive) {
          setError(
            reason instanceof Error ? reason.message : "Gagal memuat data",
          );
        }
      }
    }

    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);

    return () => {
      alive = false;
      window.clearInterval(timer);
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
        if (alive) {
          setLatestGru({
            predictions: [],
            error:
              reason instanceof Error
                ? reason.message
                : "Gagal menghubungi API GRU",
          });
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
      Number.isFinite(Date.parse(item.target_ts)),
  );

  const co2SourceId = data?.current.co2DeviceId;
  const co2SourceName =
    GRU_DEVICES.find((device) => device.id === co2SourceId)?.name ?? co2SourceId;

  const selectedDevice = GRU_DEVICES.find((device) => device.id === deviceId);
  const reading = data?.deviceReadings?.[deviceId];

  const co2 = isLive ? reading?.co2 : data?.current.co2;
  const temperature = isLive ? reading?.tempIn : data?.current.tempIn;
  const humidity = isLive ? reading?.humIn : data?.current.humIn;
  const motion = isLive ? reading?.motion : data?.current.occupied;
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
              Pembacaan sensor per perangkat, prediksi GRU, dan rekomendasi
              ventilasi ruang
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-base text-muted">
          <span className="inline-flex items-center gap-2 rounded-full bg-paper px-4 py-2 font-medium text-ink ring-1 ring-line/60">
            <span
              className={`size-2.5 rounded-full ${
                error ? "bg-high" : "bg-good live-dot"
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
          Data ruang terakhir diperbarui lebih dari 1 menit lalu. Nilai yang
          tampil mungkin sudah tidak terkini.
        </p>
      )}

      {!data ? (
        <p className="mt-16 text-center text-lg text-muted">Memuat data sensor…</p>
      ) : (
        <div className="mt-8 space-y-6">
          <div className="grid gap-6 lg:grid-cols-[1.2fr_1fr]">
            <Gauge
              current={data.current.co2}
              simulatedPrediction={
                isLive ? undefined : data.forecast.at(-1)?.co2
              }
            >
              <p className="mt-4 text-sm text-muted">
                {!isLive
                  ? "Pembacaan CO₂ simulasi untuk ruang GD 525."
                  : co2SourceName
                    ? `Sumber: ${co2SourceName} · ${fmtTime(data.updatedAt)} WIB`
                    : "Sumber perangkat belum tersedia."}
              </p>
            </Gauge>

            <RecommendationCard rec={data.recommendation} simulated={!isLive} />
          </div>

          <section aria-labelledby="device-section-title" className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 id="device-section-title" className="text-lg font-semibold">
                  {isLive
                    ? `Data perangkat · ${selectedDevice?.name ?? deviceId}`
                    : "Pembacaan sensor simulasi"}
                </h2>

                {isLive && (
                  <p className="mt-1 text-sm text-muted">
                    {reading
                      ? `Pembacaan terakhir pukul ${fmtTime(reading.t)} WIB`
                      : "Belum ada pembacaan dari perangkat ini."}
                  </p>
                )}
              </div>

              {isLive && (
                <label className="flex flex-wrap items-center gap-2 text-sm text-muted">
                  Perangkat untuk sensor dan prediksi GRU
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
              )}
            </div>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatTile
                icon={Wind}
                label="CO₂ terukur"
                value={co2 != null ? fmt(co2) : "Tidak tersedia"}
                unit={co2 != null ? "ppm" : undefined}
                hint="Konsentrasi CO₂ dari sensor"
                accent="var(--color-ink)"
              />

              <StatTile
                icon={Thermometer}
                label="Suhu"
                value={temperature != null ? fmt1(temperature) : "Tidak tersedia"}
                unit={temperature != null ? "°C" : undefined}
                hint={isLive ? "Suhu dari perangkat terpilih" : "Suhu simulasi"}
                accent="var(--color-high)"
              />

              <StatTile
                icon={Droplets}
                label="Kelembapan"
                value={humidity != null ? fmt(humidity) : "Tidak tersedia"}
                unit={humidity != null ? "%" : undefined}
                hint="Kelembapan relatif dari sensor"
                accent="#2b7a9b"
              />

              <StatTile
                icon={Users}
                label="Gerakan (PIR)"
                value={
                  motion == null
                    ? "Tidak tersedia"
                    : motion
                      ? "Gerakan terdeteksi"
                      : "Tidak ada gerakan"
                }
                hint="Status PIR pada pembacaan terakhir"
                accent="var(--color-good)"
              />
            </div>

            {isLive && (
              <div
                className="rounded-2xl border border-line bg-paper p-4"
                aria-live="polite"
              >
                <h3 className="text-base font-semibold">Prediksi GRU t+15</h3>

                {forecast ? (
                  <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1">
                    <p className="text-3xl font-bold tabular-nums">
                      {fmt(forecast.co2_ppm)}{" "}
                      <span className="text-lg font-medium text-muted">ppm</span>
                    </p>

                    <p className="text-sm text-muted">
                      Target {fmtTime(Date.parse(forecast.target_ts))} WIB ·{" "}
                      {formatGruProfile(forecast.profile)}
                    </p>
                  </div>
                ) : (
                  <p className="mt-1 text-sm text-muted">
                    {gruLoading
                      ? "Memuat prediksi GRU…"
                      : "Prediksi GRU belum tersedia untuk perangkat ini."}
                  </p>
                )}
              </div>
            )}
          </section>

          <GRUSection
            latest={predictions}
            latestError={latestGru?.error ?? null}
            loading={gruLoading}
          />

          <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
            <CO2Chart history={data.history} />
            <EventList events={data.events} />
          </div>
        </div>
      )}

      <footer className="mt-12 text-base text-ink/70">
        Ambang utama 1.000 ppm. Rekomendasi ventilasi disampaikan melalui
        dashboard dan indikator LED.
      </footer>
    </main>
  );
}