
import argparse
import numpy as np
import pandas as pd
from pathlib import Path

ML = Path(__file__).parent

ap = argparse.ArgumentParser()
ap.add_argument(
    "--seeds",
    nargs="+",
    default=["42", "43", "44", "45", "46"]
)
ap.add_argument(
    "--thr",
    type=float,
    default=20.0,
    help="ambang |tren 15 menit terakhir| (ppm) untuk 'bergerak'"
)
a = ap.parse_args()

NAMES = [
    "A",
    "A_co2_only",
    "B_co2_only",
    "B_co2_pir",
    "B_multi"
]


def rmse(e):
    return float(np.sqrt(np.mean(np.square(e)))) if len(e) else np.nan


def mae(e):
    return float(np.mean(np.abs(e))) if len(e) else np.nan


def load(path):
    d = pd.read_csv(
        path,
        parse_dates=["target_utc"]
    ).set_index("target_utc").sort_index()

    prev = d["persistence_co2_ppm"].copy()
    prev.index = prev.index + pd.Timedelta(minutes=15)

    # Perubahan CO2 selama 15 menit sebelumnya
    d["past_delta"] = (
        d["persistence_co2_ppm"] - prev.reindex(d.index)
    )

    return d


def stats(d, col, thr):
    err = d[col] - d["actual_co2_ppm"]

    valid = d["past_delta"].notna()
    mov = valid & (d["past_delta"].abs() >= thr)
    calm = valid & (d["past_delta"].abs() < thr)

    return {
        "RMSE_all": rmse(err),
        "MAE_all": mae(err),
        "RMSE_moving": rmse(err[mov]),
        "RMSE_calm": rmse(err[calm]),
        "n_moving": int(mov.sum()),
        "n_calm": int(calm.sum()),
    }


# Mengumpulkan hasil setiap model dan seed
rows = []

for name in NAMES:
    for s in a.seeds:
        p = (
            ML
            / "models"
            / "real"
            / f"{name}_seed{s}"
            / "test_predictions.csv"
        )

        if not p.exists():
            print("lewati (tidak ada):", p)
            continue

        d = load(p)

        rows.append({
            "model": name,
            "seed": s,
            "who": "GRU",
            **stats(d, "predicted_co2_ppm", a.thr)
        })

        rows.append({
            "model": name,
            "seed": s,
            "who": "persistence",
            **stats(d, "persistence_co2_ppm", a.thr)
        })


# Membuat DataFrame hasil per seed
df = pd.DataFrame(rows)

if df.empty:
    raise SystemExit(
        "\nTidak ada hasil eksperimen yang ditemukan. "
        "Periksa folder models/real/ dan nama folder eksperimen."
    )


# Menghitung rata-rata dan standar deviasi antar-seed
metrics = [
    "RMSE_all",
    "MAE_all",
    "RMSE_moving",
    "RMSE_calm"
]

out = []

for (model, who), g in df.groupby(
    ["model", "who"],
    sort=False
):
    r = {
        "model": model,
        "who": who,
        "n_seed": len(g),
        "n_moving": int(g["n_moving"].iloc[0]),
        "n_calm": int(g["n_calm"].iloc[0])
    }

    for m in metrics:
        sd = g[m].std(ddof=1) if len(g) > 1 else 0.0
        r[m] = f"{g[m].mean():.2f} ± {sd:.2f}"

    out.append(r)


# Menampilkan ringkasan
res = pd.DataFrame(out)

print(
    f"\nAmbang bergerak: |tren 15 menit| >= {a.thr} ppm\n"
)

print(res.to_string(index=False))


# Menyimpan hasil
output_dir = ML / "models" / "real"
output_dir.mkdir(parents=True, exist_ok=True)

res.to_csv(
    output_dir / "summary_seeds.csv",
    index=False
)

df.to_csv(
    output_dir / "summary_per_seed.csv",
    index=False
)

print(
    "\nDisimpan:"
    "\n- models/real/summary_seeds.csv"
    "\n- models/real/summary_per_seed.csv"
)
