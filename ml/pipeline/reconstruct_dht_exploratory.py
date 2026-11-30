#!/usr/bin/env python3
"""Buat DATA TURUNAN untuk eksplorasi ML saat DHT22 hilang lama.

Metode:
- Nilai DHT22 terukur dipertahankan (dan short forward-fill dari prepare.py).
- Kekosongan panjang diisi estimasi profil harian median suhu/RH dari
  pengukuran asli pada TRAIN SAJA (tanpa membaca VAL/TEST untuk statistik).
- Kolom asal nilai selalu disertakan; SQLite/CSV sumber tidak dimodifikasi.
- Label CO2 dan penanda target_observed tidak pernah dimodifikasi.

ESTIMASI BUKAN PEMBACAAN SENSOR. Jangan mengklaim dataset ini sebagai
hasil pengukuran DHT22 atau memakai nilainya untuk validasi sensor.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DHT = ("temp_in_c", "hum_in_pct")
LABEL_COLUMNS = ("co2_ppm", "target_observed", "minute_utc", "split")
SOURCE_COLUMNS = ("temp_source", "hum_source", "estimated_dht")
REQUIRED_COLUMNS = {
    "minute_utc", "split", "co2_ppm", "temp_in_c", "hum_in_pct", "pir",
    "target_observed", "features_valid", "n_temp", "n_hum",
    "filled_temp_in_c", "filled_hum_in_pct",
}
LIMITS = {"temp_in_c": (-10.0, 60.0), "hum_in_pct": (0.0, 100.0)}


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if not path.is_file():
        raise FileNotFoundError(f"Tidak ditemukan: {path}")
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        headers = list(reader.fieldnames or [])
        if not REQUIRED_COLUMNS.issubset(headers):
            raise ValueError(f"Kolom wajib tidak ada: {sorted(REQUIRED_COLUMNS - set(headers))}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"File tidak memiliki data: {path}")
    if any(row["split"] not in {"train", "val", "test"} for row in rows):
        raise ValueError("Nilai split harus train/val/test")
    return headers, rows


def number(value: str | None) -> float | None:
    try:
        result = float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return result if result is not None and math.isfinite(result) else None


def original_train_hourly(rows: list[dict], field: str, min_hour_samples: int) -> dict[int, float]:
    """Hanya sampel DHT22 terukur di TRAIN, bukan hasil pengisian atau VAL/TEST."""
    groups: dict[int, list[float]] = defaultdict(list)
    count_column = "n_temp" if field == "temp_in_c" else "n_hum"
    filled_column = "filled_" + field
    lower, upper = LIMITS[field]
    for row in rows:
        if row["split"] != "train":
            continue
        if row[filled_column] != "0":
            continue
        if (number(row[count_column]) or 0) < 5:
            continue
        value = number(row[field])
        if value is None or not lower <= value <= upper:
            continue
        stamp = datetime.fromisoformat(row["minute_utc"].replace("Z", "+00:00"))
        groups[stamp.hour].append(value)
    profiles = {hour: statistics.median(v) for hour, v in groups.items()
                if len(v) >= min_hour_samples}
    if len(profiles) < 2:
        raise ValueError(
            f"Data TRAIN terukur tidak cukup untuk estimasi {field}: "
            f"hanya {len(profiles)} jam dengan >= {min_hour_samples} sampel"
        )
    return profiles


def time_of_day_estimate(stamp: datetime, profile: dict[int, float]) -> float:
    """Interpolasi antar median jam pada siklus 24h, tanpa noise acak."""
    point = stamp.hour * 60 + stamp.minute + stamp.second / 60
    anchors = sorted((hour * 60 + 30, value) for hour, value in profile.items())
    before = [(minute, value) for minute, value in anchors if minute <= point]
    after = [(minute, value) for minute, value in anchors if minute > point]
    left = before[-1] if before else (anchors[-1][0] - 1440, anchors[-1][1])
    right = after[0] if after else (anchors[0][0] + 1440, anchors[0][1])
    weight = (point - left[0]) / (right[0] - left[0])
    return left[1] * (1 - weight) + right[1] * weight


def reconstruct(input_dir: Path, output_dir: Path, min_hour_samples: int = 30) -> dict:
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    if output_dir == input_dir or input_dir in output_dir.parents:
        raise ValueError("Output harus di luar folder dataset asli")
    if min_hour_samples < 1:
        raise ValueError("min_hour_samples harus >=1")
    source = input_dir / "multivariate" / "minutes.csv"
    headers, rows = read_csv(source)
    before = [tuple(r[col] for col in LABEL_COLUMNS) for r in rows]
    profiles = {field: original_train_hourly(rows, field, min_hour_samples) for field in DHT}
    counts = {field: {"observed": 0, "short_ffill": 0, "historical_estimate": 0} for field in DHT}
    for row in rows:
        stamp = datetime.fromisoformat(row["minute_utc"].replace("Z", "+00:00"))
        sources = []
        for field in DHT:
            source_flag = "observed"
            if number(row[field]) is None:
                estimate = time_of_day_estimate(stamp, profiles[field])
                lo, hi = LIMITS[field]
                row[field] = f"{min(hi, max(lo, estimate)):.3f}"
                source_flag = "historical_estimate"
            elif row["filled_" + field] == "1":
                source_flag = "short_ffill"
            counts[field][source_flag] += 1
            sources.append(source_flag)
        row["temp_source"], row["hum_source"] = sources
        row["estimated_dht"] = str(int("historical_estimate" in sources))
        row["features_valid"] = str(int(all(number(row[col]) is not None for col in (
            "co2_ppm", "temp_in_c", "hum_in_pct", "pir"
        ))))
    after = [tuple(r[col] for col in LABEL_COLUMNS) for r in rows]
    if before != after:
        raise AssertionError("Kolom label CO2 atau waktu berubah")

    # Output EKSPLORASI benar-benar terpisah dari sumber dan metadata asal data selalu ada.
    output_dir.joinpath("multivariate").mkdir(parents=True, exist_ok=True)
    output_dir.joinpath("co2_only").mkdir(parents=True, exist_ok=True)
    outpath = output_dir / "multivariate" / "minutes.csv"
    with outpath.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers + [c for c in SOURCE_COLUMNS if c not in headers])
        writer.writeheader()
        writer.writerows(rows)
    original_co2 = input_dir / "co2_only" / "minutes.csv"
    if not original_co2.is_file():
        raise FileNotFoundError(f"Tidak ditemukan: {original_co2}")
    shutil.copyfile(original_co2, output_dir / "co2_only" / "minutes.csv")

    report = {
        "data_status": "EXPLORATORY_ESTIMATES_NOT_SENSOR_MEASUREMENTS",
        "input_device_dir": str(input_dir),
        "output_dir": str(output_dir),
        "method": "training-only historical hourly median (smooth diurnal interpolation)",
        "train_only_reference": True,
        "original_co2_labels_unchanged": True,
        "original_inputs_not_modified": True,
        "minimum_measured_samples_per_hour": min_hour_samples,
        "historical_hourly_median": {name: {str(k): round(v, 3) for k, v in profiles[name].items()} for name in DHT},
        "counts": counts,
        "warning": "Nilai historical_estimate bukan pengukuran DHT22; hanya untuk eksperimen sensitivitas/eksplorasi, bukan pelaporan hasil sensor nyata.",
    }
    (output_dir / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--min-hour-samples", type=int, default=30)
    args = parser.parse_args()
    print(json.dumps(reconstruct(args.input_dir, args.out_dir, args.min_hour_samples), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
