#!/usr/bin/env python3
"""Jalankan E0/E1/E2 pada KEDUA ESP32, tanpa mencampur sequence antarperangkat.

Pemakaian:
    python ml/pipeline/run_both.py \
      --first ml/data/processed/development/dht_estimated_esp32_gd525 \
      --second ml/data/processed/gd525/esp32_gd525_02 \
      --out ml/reports/gd525/dual_device_dev \
      --lookbacks 15 --hidden 32 --epochs 2

Per perangkat: split 70/15/15, scaling train-only, pilih model dari validasi.
Hasil ringkasan antarperangkat hanya untuk melihat kinerja dua eksperimen;
model disimpan terpisah dan tidak ada rerata pembacaan sensor.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from train import metrics, run

WIB = timezone(timedelta(hours=7))
MODEL_COLUMNS = {
    "E0_persistence": "E0_persistence_ppm",
    "E1_GRU_co2_only": "E1_gru_co2_only_ppm",
    "E2_GRU_multivariate": "E2_gru_multivariate_ppm",
}
DEVICE_DIRS = ("esp32_gd525", "esp32_gd525_02")


def verify_source(source: Path) -> dict:
    """Validasi manifest dan CSV agar lokasi dataset tak tertukar."""
    source = source.resolve()
    for profile in ("co2_only", "multivariate"):
        path = source / profile / "minutes.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Dataset tidak ditemukan: {path}")
    path = source / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"Manifest sumber tidak ditemukan: {path}")
    raw = path.read_bytes()
    info = json.loads(raw)
    return {
        "source_dir": str(source),
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "data_status": info.get("data_status", "PREPARED_DEVICE_DATASET"),
        "source_device_id": info.get("device_id"),
        "reconstruction_method": info.get("method") if info.get("data_status") else None,
    }


def load_predictions(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Hasil prediksi tidak ditemukan: {path}")
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        needed = {"target_utc", "actual_co2_ppm", *MODEL_COLUMNS.values()}
        if not needed.issubset(reader.fieldnames or []):
            raise ValueError(f"Kolom prediksi kurang: {sorted(needed - set(reader.fieldnames or []))}")
        parsed = []
        previous = None
        for row in reader:
            stamp = datetime.fromisoformat(row["target_utc"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("Timestamp prediksi tidak memiliki zona waktu")
            stamp = stamp.astimezone(timezone.utc)
            if previous is not None and stamp <= previous:
                raise ValueError("Timestamp test harus unik dan menaik")
            previous = stamp
            values = {"target_utc": row["target_utc"], "_timestamp": stamp}
            for key in ("actual_co2_ppm", *MODEL_COLUMNS.values()):
                values[key] = float(row[key])
                if not math.isfinite(values[key]):
                    raise ValueError(f"Nilai non-finite pada {key}")
            local = stamp.astimezone(WIB)
            values["day_type"] = "weekday" if local.weekday() < 5 else "weekend"
            parsed.append(values)
    if not parsed:
        raise ValueError(f"CSV prediksi kosong: {path}")
    return parsed


def summarize_predictions(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "models": {}}
    actual = [r["actual_co2_ppm"] for r in rows]
    return {
        "n": len(rows),
        "models": {
            name: metrics(actual, [r[column] for r in rows])
            for name, column in MODEL_COLUMNS.items()
        },
    }


def write_summary_csv(path: Path, results: dict) -> None:
    columns = ["device_id", "day_type", "model", "n", "MAE_ppm", "RMSE_ppm", "R2"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        for device_id, record in results["by_device"].items():
            for day_type in ("all", "weekday", "weekend"):
                for model, data in record[day_type]["models"].items():
                    writer.writerow({
                        "device_id": device_id, "day_type": day_type,
                        "model": model, **data,
                    })
        for model, data in results["pooled_observations"]["models"].items():
            writer.writerow({"device_id": "BOTH_POOLED_EVALUATION_ONLY",
                             "day_type": "all", "model": model, **data})


def run_dual(args: argparse.Namespace) -> dict:
    if args.out.resolve() in (args.first.resolve(), args.second.resolve()):
        raise ValueError("Output harus berbeda dari folder input")
    if args.first.resolve() == args.second.resolve():
        raise ValueError("Kedua perangkat harus memiliki folder input berbeda")

    sources = {DEVICE_DIRS[0]: args.first, DEVICE_DIRS[1]: args.second}
    verified = {device: verify_source(path) for device, path in sources.items()}
    if verified[DEVICE_DIRS[1]]["source_device_id"] not in (None, DEVICE_DIRS[1]):
        raise ValueError("Manifest ESP32 kedua tidak sesuai dengan device_id")

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    by_device: dict[str, dict] = {}
    pooled: list[dict] = []
    training = {}

    for device_id in DEVICE_DIRS:
        print(f"\n===== {device_id}: E0/E1/E2 =====", flush=True)
        result = run(
            input_dir=sources[device_id],
            output_dir=out / device_id,
            lookbacks=args.lookbacks,
            hiddens=args.hidden,
            horizon=args.horizon,
            epochs=args.epochs,
            patience=args.patience,
            batch=args.batch,
            lr=args.lr,
            seed=args.seed,
            device=args.device,
            min_windows=args.min_windows,
            layers=args.layers,
        )
        rows = load_predictions(out / device_id / "predictions_test.csv")
        if len(rows) != result["test_target_count"]:
            raise AssertionError(f"Jumlah prediksi test tidak cocok: {device_id}")
        by_device[device_id] = {
            "all": summarize_predictions(rows),
            "weekday": summarize_predictions([r for r in rows if r["day_type"] == "weekday"]),
            "weekend": summarize_predictions([r for r in rows if r["day_type"] == "weekend"]),
        }
        training[device_id] = {
            "test_target_count": result["test_target_count"],
            "validation_target_count": result["validation_target_count"],
            "best_configurations": result["best_configurations"],
            "input_source": verified[device_id],
        }
        pooled.extend(rows)
        print(f"Selesai {device_id}: test={len(rows)}, "
              f"weekday={by_device[device_id]['weekday']['n']}, "
              f"weekend={by_device[device_id]['weekend']['n']}", flush=True)

    pooled_summary = summarize_predictions(pooled)
    # R2 global terdistorsi oleh perbedaan baseline level dua sensor.
    for record in pooled_summary["models"].values():
        record["R2"] = None

    report = {
        "title": "GD525: E0/E1/E2 on two independent ESP32 datasets",
        "horizon_minutes": args.horizon,
        "model_selection": "validation_RMSE_only_per_device",
        "dataset_combination": "separate_training_and_test_for_each_device",
        "time_groups": "weekday/weekend based on target timestamp in WIB; NOT verified class attendance",
        "training": training,
        "by_device": by_device,
        "pooled_observations": pooled_summary,
        "pooled_note": "Descriptive pooled errors across two distinct device models; not one jointly-trained GRU.",
    }
    (out / "dual_results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_summary_csv(out / "dual_comparison.csv", report)
    print("\n===== RINGKASAN MAE (ppm) =====")
    for device_id in DEVICE_DIRS:
        record = by_device[device_id]
        print(f"{device_id}: n={record['all']['n']}, weekday={record['weekday']['n']}, weekend={record['weekend']['n']}")
        for model, value in record["all"]["models"].items():
            print(f"  {model}: MAE={value['MAE_ppm']:.3f}; RMSE={value['RMSE_ppm']:.3f}; R2={value['R2']}")
    print(f"\nTersimpan: {out / 'dual_comparison.csv'}")
    print(f"Tersimpan: {out / 'dual_results.json'}")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--first", type=Path, required=True,
                    help="Folder ESP32 pertama dengan co2_only/, multivariate/, manifest.json")
    ap.add_argument("--second", type=Path, required=True,
                    help="Folder ESP32 kedua dengan co2_only/, multivariate/, manifest.json")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--lookbacks", nargs="+", type=int, default=[15, 30, 60])
    ap.add_argument("--hidden", nargs="+", type=int, default=[32, 64])
    ap.add_argument("--horizon", type=int, default=15)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=8)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=0.001)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    ap.add_argument("--min-windows", type=int, default=30)
    ap.add_argument("--layers", type=int, default=1)
    args = ap.parse_args()
    run_dual(args)


if __name__ == "__main__":
    main()
