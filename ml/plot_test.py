"""Grafik aktual vs GRU vs persistence, satu hari kerja (WIB). Jalankan dari folder ml."""
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as md
import matplotlib.pyplot as plt
import pandas as pd

RUNS = [("REF_D1_seed42", "Device 1"), ("T1_D2_seed42", "Device 2 (zero-shot)")]


def load(name):
    d = pd.read_csv(f"models/transfer/{name}/test_predictions.csv")
    d.index = pd.to_datetime(d.target_utc, utc=True).dt.tz_convert("Asia/Jakarta")
    return d


# Hari kerja dengan data hampir penuh dan rentang CO2 device 1 terbesar
ref = load(RUNS[0][0])
g = ref.groupby(ref.index.date).actual_co2_ppm.agg(["count", "min", "max"])
g = g[(g["count"] >= 1200) & (pd.to_datetime(g.index).weekday < 5)]
if g.empty:
    raise SystemExit("Tidak ada hari kerja dengan data cukup.")
day = (g["max"] - g["min"]).idxmax()

fig, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
for ax, (name, title) in zip(axes, RUNS):
    d = load(name)
    d = d[d.index.date == day].resample("1min").mean(numeric_only=True)  # celah tetap kosong
    ax.plot(d.index, d.actual_co2_ppm, color="black", lw=1.5, label="Aktual")
    ax.plot(d.index, d.predicted_co2_ppm, color="#d95f02", lw=1.1, label="GRU")
    ax.plot(d.index, d.persistence_co2_ppm, color="#1f77b4", lw=1, ls="--", label="Persistence")
    ax.set_title(title)
    ax.set_ylabel("CO2 (ppm)")
    ax.grid(alpha=.3)
axes[0].legend()
axes[1].xaxis.set_major_formatter(md.DateFormatter("%H:%M", tz=d.index.tz))
axes[1].set_xlabel("Waktu target (WIB)")
fig.suptitle(f"Prediksi CO2 15 menit ke depan, {day} (seed 42)")
fig.tight_layout()
Path("reports").mkdir(exist_ok=True)
out = f"reports/aktual_vs_prediksi_{day}.png"
fig.savefig(out, dpi=200)
print("Tersimpan:", out)