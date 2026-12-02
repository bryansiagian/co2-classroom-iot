#!/usr/bin/env python3
"""GD525: ekspor SQLite read-only -> grid 1 menit per device dan profil.

Ketentuan: waktu received_at UTC, split kronologis sebelum pengisian,
forward-fill kausal <= 5 menit pada fitur (tidak pernah membuat label sintetis).
Tidak mengubah basis data, firmware, atau data milik perangkat lain.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

FEATURES = ("co2_ppm", "temp_in_c", "hum_in_pct", "pir")
FIELDS = (
    "minute_utc", "split", "status", "n_received", "n_co2", "n_temp", "n_hum", "n_pir",
    "co2_ppm", "temp_in_c", "hum_in_pct", "pir", "target_observed", "features_valid",
    "filled_co2_ppm", "filled_temp_in_c", "filled_hum_in_pct", "filled_pir",
)
RANGES = {"co2_ppm": (350, 5000), "temp_in_c": (-10, 60), "hum_in_pct": (0, 100)}
WIB = timezone(timedelta(hours=7))


def utc(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError(f"Timestamp harus memiliki offset zona waktu: {value}")
    return result.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def finite_range(value, low: float, high: float) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high


def array_flags(value: str | None) -> list[str] | None:
    try:
        result = json.loads(value or "[]")
        return [str(x).lower() for x in result] if isinstance(result, list) else None
    except (TypeError, ValueError):
        return None


def fetch(db: Path, room: str, device: str, start: datetime, end: datetime | None) -> list[sqlite3.Row]:
    if not db.is_file():
        raise FileNotFoundError(f"Database tidak ditemukan: {db}")
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        # Gunakan received_at; measured_at_utc saat ini belum andal.
        rows = conn.execute(
            """SELECT id, received_at, co2_ppm, temp_in_c, hum_in_pct,
                      pir, quality_flags, faults
                 FROM sensor_reading
                WHERE room_id = ? AND device_id = ?
                ORDER BY received_at, id""",
            (room, device),
        )
        result = []
        for row in rows:
            try:
                ts = utc(row["received_at"])
            except (ValueError, TypeError, AttributeError):
                continue
            if ts >= start and (end is None or ts < end):
                result.append(row)
    return result


def aggregate(rows: list[sqlite3.Row], expected: int, minimum: int) -> list[dict]:
    if not rows:
        raise ValueError("Tidak ada record pada periode dan device yang dipilih")
    grouped: dict[datetime, list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        minute = utc(r["received_at"]).replace(second=0, microsecond=0)
        grouped[minute].append(r)
    start, end = min(grouped), max(grouped)
    output: list[dict] = []
    minute = start
    while minute <= end:
        packet = grouped.get(minute, [])
        vals: dict[str, list[float]] = {name: [] for name in FEATURES}
        for reading in packet:
            faults = array_flags(reading["faults"])
            flags = array_flags(reading["quality_flags"])
            if faults is None or flags is None:
                continue
            if any(f == "suspect" or f.endswith("_suspect") for f in flags):
                continue
            # Hanya fault DHT22 boleh dilewati untuk CO2 / PIR.
            if any(f not in {"temperature", "humidity"} for f in faults):
                continue
            for field in FEATURES:
                raw = reading[field]
                if field == "temp_in_c" and "temperature" in faults:
                    continue
                if field == "hum_in_pct" and "humidity" in faults:
                    continue
                if field == "pir":
                    if type(raw) is int and raw in (0, 1):
                        vals[field].append(float(raw))
                else:
                    lo, hi = RANGES[field]
                    if finite_range(raw, lo, hi):
                        vals[field].append(float(raw))
        counts = {name: len(vals[name]) for name in FEATURES}
        data = {name: None for name in FEATURES}
        for name in FEATURES:
            if counts[name] >= minimum:
                data[name] = max(vals[name]) if name == "pir" else sum(vals[name]) / counts[name]
        # Dua menit tepi dikecualikan agar tidak menganggap menit parsial lengkap.
        boundary = minute in (start, end)
        if boundary:
            data = {name: None for name in FEATURES}
        status = "boundary" if boundary else ("missing" if not packet else "recorded")
        output.append({
            "minute_utc": iso(minute), "status": status,
            "n_received": len(packet), "n_co2": counts["co2_ppm"],
            "n_temp": counts["temp_in_c"], "n_hum": counts["hum_in_pct"],
            "n_pir": counts["pir"], **data,
            "target_observed": int(data["co2_ppm"] is not None),
        })
        minute += timedelta(minutes=1)
    return output


def bounds(length: int) -> tuple[int, int]:
    if length < 6:
        raise ValueError("Periode terlalu pendek untuk split kronologis")
    a, b = int(length * .70), int(length * .85)
    if not 0 < a < b < length:
        raise ValueError("Split kronologis tidak valid")
    return a, b


def prepare_profile(grid: list[dict], profile: str, max_fill: int = 5) -> tuple[list[dict], dict]:
    if profile not in {"co2_only", "multivariate"}:
        raise ValueError(f"Profil tidak dikenal: {profile}")
    fields = ("co2_ppm",) if profile == "co2_only" else FEATURES
    a, b = bounds(len(grid))
    output = []
    last_valid: dict[str, tuple[datetime, float]] = {}
    old_split = None
    for i, original in enumerate(grid):
        current_split = "train" if i < a else ("val" if i < b else "test")
        if current_split != old_split:
            last_valid = {}  # Mencegah pengisian lintas train/val/test.
            old_split = current_split
        now = utc(original["minute_utc"])
        row = dict(original)
        row["split"] = current_split
        for feature in FEATURES:
            row[f"filled_{feature}"] = 0
        for field in fields:
            value = original[field]
            if value is not None:
                last_valid[field] = (now, float(value))
            elif field in last_valid:
                last_time, last_value = last_valid[field]
                if 0 < (now - last_time).total_seconds() / 60 <= max_fill:
                    row[field] = last_value
                    row[f"filled_{field}"] = 1
        # Label t+15 WAJIB pengukuran CO2 yang memenuhi minimal sampel.
        row["target_observed"] = original["target_observed"]
        row["features_valid"] = int(all(row[field] is not None for field in fields))
        if profile == "co2_only":
            for field in ("temp_in_c", "hum_in_pct", "pir"):
                row[field] = None
        output.append(row)
    stat = {
        "profile": profile, "feature_order": list(fields), "minutes": len(output),
        "target_observed": sum(r["target_observed"] for r in output),
        "features_valid": sum(r["features_valid"] for r in output),
        "filled_by_feature": {f: sum(r[f"filled_{f}"] for r in output) for f in fields},
        "split_boundaries": {"train_end_exclusive": grid[a]["minute_utc"], "test_start": grid[b]["minute_utc"]},
        "split_rows": {name: sum(r["split"] == name for r in output) for name in ("train", "val", "test")},
    }
    return output, stat


def write_minutes(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: "" if row.get(name) is None else row[name] for name in FIELDS})


def export(db: Path, out: Path, room: str, device: str, start: datetime,
           end: datetime | None, expected: int = 6, minimum: int = 5,
           max_fill: int = 5) -> dict:
    if expected < 1 or minimum < 1 or minimum > expected or max_fill < 0:
        raise ValueError("Syarat: expected>=minimum>=1, max_fill>=0")
    packet = fetch(db, room, device, start, end)
    grid = aggregate(packet, expected, minimum)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "source": str(db.resolve()), "room_id": room, "device_id": device,
        "start_utc_inclusive": iso(start), "end_utc_exclusive": iso(end) if end else None,
        "timestamp_source": "received_at", "raw_rows": len(packet),
        "expected_samples_per_minute": expected, "minimum_samples_per_minute": minimum,
        "max_causal_fill_minutes": max_fill,
        "minute_first": grid[0]["minute_utc"], "minute_last": grid[-1]["minute_utc"],
        "method": "70/15/15 chronological time-grid split; causal feature ffill within split; original CO2 only for labels",
        "profiles": {},
    }
    for profile in ("co2_only", "multivariate"):
        rows, stats = prepare_profile(grid, profile, max_fill)
        write_minutes(out / profile / "minutes.csv", rows)
        manifest["profiles"][profile] = stats
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, required=True, help="Gunakan snapshot SQLite, bukan DB aktif")
    ap.add_argument("--room", default="gd525")
    ap.add_argument("--device-id", required=True)
    ap.add_argument("--start-utc", required=True, help="ISO 8601, contoh 2026-11-27T13:23:00Z")
    ap.add_argument("--end-utc", default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--expected", type=int, default=6)
    ap.add_argument("--min-samples", type=int, default=5)
    ap.add_argument("--max-fill", type=int, default=5)
    args = ap.parse_args()
    start, end = utc(args.start_utc), utc(args.end_utc) if args.end_utc else None
    if end is not None and end <= start:
        ap.error("--end-utc harus setelah --start-utc")
    report = export(args.db, args.out, args.room, args.device_id, start, end,
                    args.expected, args.min_samples, args.max_fill)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
