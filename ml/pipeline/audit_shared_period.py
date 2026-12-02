#!/usr/bin/env python3
"""Audit a shared evaluation period for the two GD 525 devices from a SQLite snapshot."""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from evaluate_ventilation import observed_crossings
from prepare import aggregate, fetch, iso, prepare_profile, utc, write_minutes
from train import PROFILES, load_rows, windows

DEVICES = ("esp32_gd525", "esp32_gd525_02")
MINUTE = timedelta(minutes=1)
HORIZON = 15


def audit(db: Path, out: Path, start: datetime | None, end: datetime | None,
          lookback: int = 60) -> dict:
    if lookback < 1:
        raise ValueError("Lookback harus lebih besar dari nol")
    grids = {}
    for device in DEVICES:
        readings = fetch(db, "gd525", device, datetime.min.replace(tzinfo=timezone.utc), None)
        if not readings:
            raise ValueError(f"Snapshot tidak berisi pembacaan untuk {device}")
        grids[device] = aggregate(readings, expected=6, minimum=5)

    # First and last observed minutes may be partial. Restrict both devices to
    # the same interior grid before assigning any split or filling gaps.
    first = max(utc(grid[0]["minute_utc"]) + MINUTE for grid in grids.values())
    last_exclusive = min(utc(grid[-1]["minute_utc"]) for grid in grids.values())
    start = first if start is None else start
    end = last_exclusive if end is None else end
    if not first <= start < end <= last_exclusive:
        raise ValueError(f"Periode harus berada dalam irisan {iso(first)} hingga {iso(last_exclusive)} (eksklusif)")
    if any(t.second or t.microsecond for t in (start, end)):
        raise ValueError("Batas waktu harus tepat pada awal menit")
    if end - start < 6 * MINUTE:
        raise ValueError("Periode bersama terlalu pendek untuk pembagian data")

    report = {
        "snapshot": db.name, "timestamp_source": "received_at", "start_utc": iso(start),
        "end_exclusive_utc": iso(end), "minutes": (end - start) // MINUTE,
        "lookback_minutes": lookback, "horizon_minutes": HORIZON, "devices": {}, "shared_test": {},
    }
    test_targets = {profile: {} for profile in PROFILES}
    for device, grid in grids.items():
        aligned = [row for row in grid if start <= utc(row["minute_utc"]) < end]
        readings = [row["co2_ppm"] for row in aligned if row["target_observed"]]
        summary = {
            "packets_received": sum(row["n_received"] for row in aligned),
            "minutes_observed_co2": len(readings),
            "minutes_missing_co2": len(aligned) - len(readings),
            "co2_min_ppm": min(readings, default=None), "co2_max_ppm": max(readings, default=None),
            "profiles": {},
        }
        for profile in PROFILES:
            rows, stats = prepare_profile(aligned, profile)
            path = out / device / profile / "minutes.csv"
            write_minutes(path, rows)
            test = [row for row in load_rows(path, profile) if row["split"] == "test"]
            targets = windows(test, lookback, HORIZON)["test"]
            test_targets[profile][device] = {row["target_ts"] for row in targets}
            summary["profiles"][profile] = {**stats, "eligible_test_targets": len(targets)}

            if profile == "co2_only":
                observed = {row["ts"]: row["x"][0] if row["target_observed"] else None for row in test}
                crossings, unknown = observed_crossings(observed, 1000)
                summary["test_1000_ppm"] = {
                    "crossings": len(crossings), "first_high_after_missing": unknown,
                    "minutes_at_or_above": sum(value is not None and value >= 1000 for value in observed.values()),
                }
        report["devices"][device] = summary

    for profile, targets in test_targets.items():
        paired = sorted(targets[DEVICES[0]] & targets[DEVICES[1]])
        output = out / f"shared_test_targets_{profile}.csv"
        with output.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(["target_ts_utc"])
            writer.writerows([iso(ts)] for ts in paired)
        report["shared_test"][profile] = {
            "targets": len(paired), "first_utc": iso(paired[0]) if paired else None,
            "last_utc": iso(paired[-1]) if paired else None, "file": output.name,
        }

    (out / "audit.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="SQLite snapshot from H200")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--start", type=utc, help="ISO 8601 with an explicit time-zone offset")
    parser.add_argument("--end", type=utc, help="Exclusive ISO 8601 bound with a time-zone offset")
    parser.add_argument("--lookback", type=int, default=60)
    args = parser.parse_args()
    try:
        report = audit(args.db, args.out, args.start, args.end, args.lookback)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
