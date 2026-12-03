"""Ekspor sensor_reading (SQLite) ke CSV untuk mode real. Hanya baca."""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("db")
ap.add_argument("--room", default=None)
ap.add_argument("--out", default="data/real/gd525_export.csv")
a = ap.parse_args()

con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
print("room_id tersedia:", pd.read_sql_query(
    "SELECT room_id, COUNT(*) n FROM sensor_reading GROUP BY room_id", con).to_dict("records"))

q = ("SELECT ts_utc, co2_ppm, temp_in_c, hum_in_pct, temp_out_c, hum_out_pct, pir, quality_flags "
     "FROM sensor_reading")
params = []
if a.room:
    q += " WHERE room_id = ?"
    params = [a.room]
df = pd.read_sql_query(q + " ORDER BY ts_utc", con, params=params)

df["timestamp"] = (pd.to_datetime(df["ts_utc"], utc=True)
                   .dt.tz_convert("Asia/Jakarta").dt.tz_localize(None))
df = df[["timestamp", "co2_ppm", "temp_in_c", "hum_in_pct",
         "temp_out_c", "hum_out_pct", "pir", "quality_flags"]]

Path(a.out).parent.mkdir(parents=True, exist_ok=True)
df.to_csv(a.out, index=False)
print(f"{len(df)} baris -> {a.out}")
print("rentang:", df["timestamp"].min(), "->", df["timestamp"].max())
print("jumlah nilai terisi per kolom:\n", df.notna().sum())