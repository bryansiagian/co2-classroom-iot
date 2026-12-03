"""SQLite -> CSV 1 menit per skenario, dengan segmen bebas celah."""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

DB = Path("data/real_db/co2_copy.db")
OUT = Path("data/processed/real")
MAX_FILL_MIN = 5      # celah <= 5 menit boleh diinterpolasi
MIN_SEGMENT_MIN = 90  # segmen lebih pendek dibuang (history 30 + horizon 60)

SCENARIOS = {
    "A":       ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-12-02T02:54:00Z", False),
    "B":       ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-11-23T00:00:00Z", True),
    "C_train": ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-11-27T00:00:00Z", False),
    "C_test":  ("esp32_gd525_02", "2026-11-27T11:30:00Z", "2026-12-02T02:54:00Z", False),
}


def build(device, start, end, use_dht):
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    df = pd.read_sql_query(
        """SELECT ts_utc, co2_ppm, temp_in_c, hum_in_pct, pir, quality_flags
           FROM sensor_reading
           WHERE device_id = ? AND ts_utc >= ? AND ts_utc < ?
           ORDER BY ts_utc""",
        con, params=(device, start, end),
    )
    con.close()

    df = df[~df["quality_flags"].str.contains("suspect", na=False)]
    df["ts"] = pd.to_datetime(df["ts_utc"], utc=True)
    df = df.drop_duplicates("ts").set_index("ts")

    r = df.resample("1min").agg(
        {"co2_ppm": "mean", "temp_in_c": "mean", "hum_in_pct": "mean", "pir": "max"}
    )
    r["n_raw"] = df["co2_ppm"].resample("1min").count()

    cols = ["co2_ppm", "pir"] + (["temp_in_c", "hum_in_pct"] if use_dht else [])
    r = r[cols + ["n_raw"]]
    for c in cols:
        r[c] = r[c].interpolate(limit=MAX_FILL_MIN, limit_area="inside")

    valid = r[cols].notna().all(axis=1)
    seg = (valid != valid.shift()).cumsum()
    r = r[valid].copy()
    r["segment_id"] = seg[valid].factorize()[0]

    sizes = r.groupby("segment_id")["co2_ppm"].transform("size")
    r = r[sizes >= MIN_SEGMENT_MIN].copy()
    r["segment_id"] = r["segment_id"].factorize()[0]
    r["device_id"] = device
    return r.reset_index().rename(columns={"ts": "ts_utc"})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", choices=SCENARIOS, required=True)
    a = ap.parse_args()

    out = build(*SCENARIOS[a.scenario])
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"real_{a.scenario}.csv"
    out.to_csv(path, index=False)

    print(f"{path}: {len(out)} baris, {out['segment_id'].nunique()} segmen")
    print(out.groupby("segment_id").size().describe().round(1))
    print("CO2 min/max/mean:", out.co2_ppm.min(), out.co2_ppm.max(), round(out.co2_ppm.mean(), 1))