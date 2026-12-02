import type { Dashboard, GruPrediction } from "./types";
import { buildMockDashboard } from "./mock";

const API = process.env.NEXT_PUBLIC_API_URL;

export const isLive = Boolean(API);

// Jika NEXT_PUBLIC_API_URL kosong -> data simulasi.
// Jika diisi -> GET {API}/api/dashboard harus mengembalikan JSON bertipe Dashboard (lihat lib/types.ts).
export async function getDashboard(): Promise<Dashboard> {
  if (!API) return buildMockDashboard(Date.now());
  const res = await fetch(`${API}/api/dashboard`, { cache: "no-store" });
  if (!res.ok) throw new Error(`API mengembalikan status ${res.status}`);
  return res.json();
}
// GRU hanya tersedia jika API live dikonfigurasi; jangan mengarang data simulasi GRU.
export async function getGruLatest(signal?: AbortSignal): Promise<GruPrediction[]> {
  if (!API) return [];
  const res = await fetch(`${API}/api/gru/latest`, { cache: "no-store", signal });
  if (!res.ok) throw new Error(`API GRU terbaru mengembalikan status ${res.status}`);
  return (await res.json()) as GruPrediction[];
}

const utcMinute = (d: Date) => `${d.toISOString().slice(0, 19)}Z`;

export async function getGruHistory(minutes = 180): Promise<GruPrediction[]> {
  if (!API) return [];
  const end = new Date();
  const start = new Date(end.getTime() - minutes * 60_000);
  const params = new URLSearchParams({
    from: utcMinute(start),
    to: utcMinute(end),
    limit: "1000",
  });
  const res = await fetch(`${API}/api/gru/predictions?${params.toString()}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Riwayat GRU mengembalikan status ${res.status}`);
  return (await res.json()) as GruPrediction[];
}
