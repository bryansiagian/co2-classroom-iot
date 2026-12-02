import type { GruPrediction } from "./types";

export const GRU_REFRESH_MS = 60_000;

export const GRU_DEVICES = [
  { id: "esp32_gd525", name: "ESP32 pertama" },
  { id: "esp32_gd525_02", name: "ESP32 kedua" },
] as const;

export function formatGruProfile(profile: GruPrediction["profile"]) {
  return profile === "co2_only" ? "GRU CO₂-only" : "GRU multivariat";
}
