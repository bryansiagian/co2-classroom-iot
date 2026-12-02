#!/usr/bin/env python3
"""Compare CO2-only GRUs on the paired t+15 test targets from the GD 525 audit."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from audit_shared_period import DEVICES, HORIZON
from prepare import iso, utc
from train import MinMax, load_rows, metrics, predict, train_one, windows


def with_device_id(samples: list[dict], device_index: int) -> list[dict]:
    # A binary indicator encodes the two known devices without mixing their time windows.
    return [{**sample, "X": tuple((*step, device_index) for step in sample["X"])} for sample in samples]


def run(prepared: Path, out: Path, device: str = "cpu", epochs: int = 30,
        fine_tune_epochs: int = 15, seed: int = 42, min_windows: int = 30) -> dict:
    if min(epochs, fine_tune_epochs, min_windows) < 1:
        raise ValueError("Epoch dan jumlah minimal window harus lebih besar dari nol")
    audit = json.loads((prepared / "audit.json").read_text(encoding="utf-8"))
    if audit["horizon_minutes"] != HORIZON:
        raise ValueError("Audit harus menggunakan horizon 15 menit")
    lookback = audit["lookback_minutes"]
    raw = [load_rows(prepared / key / "co2_only/minutes.csv", "co2_only") for key in DEVICES]
    if [(row["ts"], row["split"]) for row in raw[0]] != [(row["ts"], row["split"]) for row in raw[1]]:
        raise ValueError("Grid dan batas split harus sama untuk kedua perangkat")
    grouped = [windows(rows, lookback, HORIZON) for rows in raw]
    for key, groups in zip(DEVICES, grouped):
        for split in ("train", "val"):
            if len(groups[split]) < min_windows:
                raise ValueError(f"{key} hanya memiliki {len(groups[split])} window {split}")

    indexes = [{row["target_ts"]: row for row in groups["test"]} for groups in grouped]
    shared = sorted(indexes[0].keys() & indexes[1].keys())
    with (prepared / "shared_test_targets_co2_only.csv").open(newline="", encoding="utf-8") as fp:
        audited_targets = [utc(row["target_ts_utc"]) for row in csv.DictReader(fp)]
    if shared != audited_targets or len(shared) != audit["shared_test"]["co2_only"]["targets"]:
        raise ValueError("Daftar target uji tidak cocok dengan laporan audit")
    if len(shared) < min_windows:
        raise ValueError(f"Hanya ada {len(shared)} target uji bersama")

    import torch

    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA tidak tersedia. Gunakan --device cpu.")
    if device == "cpu":
        torch.set_num_threads(2)

    hidden, layers, patience, batch = 32, 1, 5, 128
    lr, fine_lr = 0.001, 0.0002

    def fit(train, val, scaler, *, warm_start=None):
        return train_one(train, val, scaler, hidden, layers,
                         epochs if warm_start is None else fine_tune_epochs, patience, batch,
                         lr if warm_start is None else fine_lr, seed, device, initial_state=warm_start)

    training_rows = [[row for row in rows if row["split"] == "train"] for rows in raw]
    scalers = [MinMax.fit(rows, "co2_only") for rows in training_rows]
    own = [fit(group["train"], group["val"], scaler) for group, scaler in zip(grouped, scalers)]
    # Keep the source scaler so warm-started weights receive inputs on the same scale.
    tuned = fit(grouped[1]["train"], grouped[1]["val"], scalers[0], warm_start=own[0]["state_dict"])

    pool_co2 = MinMax.fit(training_rows[0] + training_rows[1], "co2_only")
    pool_scaler = MinMax((*pool_co2.features, "device_id"), [*pool_co2.minimum, 0.0], [*pool_co2.scale, 1.0])
    pool_train = with_device_id(grouped[0]["train"], 0) + with_device_id(grouped[1]["train"], 1)
    pool_val = with_device_id(grouped[0]["val"], 0) + with_device_id(grouped[1]["val"], 1)
    pooled = fit(pool_train, pool_val, pool_scaler)

    result = {
        "snapshot": audit["snapshot"], "period_start_utc": audit["start_utc"],
        "period_end_exclusive_utc": audit["end_exclusive_utc"],
        "first_test_target_utc": iso(shared[0]), "last_test_target_utc": iso(shared[-1]),
        "test_targets_per_device": len(shared), "lookback_minutes": lookback, "horizon_minutes": HORIZON,
        "configuration": {"seed": seed, "hidden": hidden, "layers": layers, "patience": patience,
                          "learning_rate": lr, "fine_tune_learning_rate": fine_lr,
                          "max_epochs": epochs, "max_fine_tune_epochs": fine_tune_epochs},
        "epochs_used": {"own": {key: len(model["history"]) for key, model in zip(DEVICES, own)},
                        "fine_tuned": len(tuned["history"]), "pooled": len(pooled["history"])},
        "devices": {},
    }
    out.mkdir(parents=True, exist_ok=True)
    for index, key in enumerate(DEVICES):
        samples = [indexes[index][ts] for ts in shared]
        actual = [sample["y"] for sample in samples]
        forecasts = {
            "persistence": [sample["persistence"] for sample in samples],
            "gru_own": predict(own[index], samples, scalers[index], device),
            "gru_pooled_device_id": predict(pooled, with_device_id(samples, index), pool_scaler, device),
        }
        if index == 1:
            forecasts["gru_transfer_direct"] = predict(own[0], samples, scalers[0], device)
            forecasts["gru_transfer_fine_tuned"] = predict(tuned, samples, scalers[0], device)
        result["devices"][key] = {
            "train_windows": len(grouped[index]["train"]), "validation_windows": len(grouped[index]["val"]),
            "metrics": {name: metrics(actual, values) for name, values in forecasts.items()},
        }
        with (out / f"{key}_predictions_test.csv").open("w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(["target_utc", "actual_co2_ppm", *(f"{name}_ppm" for name in forecasts)])
            writer.writerows(zip(map(iso, shared), actual, *forecasts.values()))

    (out / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True, help="Output audit_shared_period.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--fine-tune-epochs", type=int, default=15)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        result = run(args.prepared, args.out, args.device, args.epochs, args.fine_tune_epochs, args.seed)
    except (OSError, ValueError, ImportError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
