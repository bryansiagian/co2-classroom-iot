"""SQLite alat / CSV demo -> all_minutes.csv (format build_windows.py & train_gru.py).
Tanpa interpolasi: menit tanpa data lengkap = status 'missing'."""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

ML = Path(__file__).resolve().parents[1]
DB = ML / "data/real_db/co2_copy.db"
OUT = ML / "data/processed"

# nama: (device, mulai, akhir, butuh_DHT)
SCENARIOS = {
    "A":       ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-12-02T02:54:00Z", False),
    "B":       ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-11-23T00:00:00Z", True),
    "C_train": ("esp32_gd525",    "2026-11-10T00:00:00Z", "2026-11-27T00:00:00Z", False),
    "C_test":  ("esp32_gd525_02", "2026-11-27T11:30:00Z", "2026-12-02T02:54:00Z", False),
}
COLS = ["co2_ppm", "temp_in_c", "hum_in_pct", "pir"]


def to_minutes(df, need_dht):
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    r = df.resample("1min").agg({"co2_ppm": "mean", "temp_in_c": "mean",
                                 "hum_in_pct": "mean", "pir": "max"})
    need = ["co2_ppm", "pir"] + (["temp_in_c", "hum_in_pct"] if need_dht else [])
    ok = r[need].notna().all(axis=1)
    if not need_dht:                       # cegah pemakaian suhu/RH tanpa sengaja
        r[["temp_in_c", "hum_in_pct"]] = float("nan")
    r["status"] = ok.map({True: "usable", False: "missing"})
    r.index.name = "minute_utc"
    r = r.reset_index()
    r["minute_utc"] = r["minute_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return r[["minute_utc", "status"] + COLS], ok


def from_db(name):
    device, start, end, need_dht = SCENARIOS[name]
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    df = pd.read_sql_query(
        """SELECT ts_utc, co2_ppm, temp_in_c, hum_in_pct, pir, quality_flags
           FROM sensor_reading WHERE device_id=? AND ts_utc>=? AND ts_utc<?
           ORDER BY ts_utc""", con, params=(device, start, end))
    con.close()
    df = df[~df["quality_flags"].str.contains("suspect", na=False)]
    df["ts"] = pd.to_datetime(df["ts_utc"], utc=True)
    return to_minutes(df, need_dht), OUT / "real" / f"all_minutes_{name}.csv"


def from_demo_csv(path):
    df = pd.read_csv(path)
    for c in COLS:
        if c not in df:
            df[c] = float("nan")
    df["ts"] = pd.to_datetime(df["timestamp"], utc=True)
    need_dht = bool(df[["temp_in_c", "hum_in_pct"]].notna().any().any())
    return to_minutes(df, need_dht), OUT / "demo" / "all_minutes.csv"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--scenario", choices=SCENARIOS)
    g.add_argument("--demo", type=Path, help="mis. data/demo/synthetic_demo.csv")
    a = ap.parse_args()

    (out, ok), path = from_db(a.scenario) if a.scenario else from_demo_csv(a.demo)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    segs = (ok != ok.shift()).cumsum()[ok].nunique()
    print(f"{path}\n  menit total={len(out)}, usable={int(ok.sum())} "
          f"({ok.mean():.1%}), segmen kontinu={segs}")