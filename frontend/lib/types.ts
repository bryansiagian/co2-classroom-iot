export type Level = "good" | "watch" | "high" | "critical";

export type Point = { t: number; co2: number };

export type Recommendation = {
  action: "none" | "watch" | "flush";
  minutes: number; // lama ventilasi (menit), 0 jika tidak perlu
  reason: string;
};

export type DashboardEvent = { t: number; text: string; level: Level };

export type Dashboard = {
  room: string;
  updatedAt: number; // epoch ms
  current: {
    co2: number;
    co2DeviceId?: string | null;
    tempIn: number;
    humIn: number;
    tempOut: number;
    humOut: number;
    occupied: boolean; // dari PIR
  };
  history: Point[]; // 1 menit sekali, urut naik
  forecast: Point[]; // t+1 .. t+15 menit
  recommendation: Recommendation;
  events: DashboardEvent[]; // terbaru di indeks 0
  deviceReadings?: Partial<Record<string, DeviceReading>>;
};
/** Hasil shadow inference GRU, satu titik t+15 per perangkat dan origin. */
export type GruPrediction = {
  room_id: string;
  device_id: string;
  origin_ts: string;
  target_ts: string;
  co2_ppm: number;
  profile: "co2_only" | "multivariate";
  model: string;
  checkpoint_sha256: string;
  lookback_minutes: number;
  horizon_minutes: number;
  last_observed_co2_ts: string;
  written_at: string;
  // Field berikut hanya ditambahkan endpoint /api/gru/latest.
  last_observed_age_s?: number;
  stale?: boolean;
};

export type DeviceReading = {
  t: number;
  co2: number | null;
  tempIn: number | null;
  humIn: number | null;
  motion: boolean | null;
};
