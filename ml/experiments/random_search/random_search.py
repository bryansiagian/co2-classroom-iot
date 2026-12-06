import csv
import json
import math
import os
import random
import sys
import time
import itertools
import subprocess
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ml/pipeline"))

from train import (
    load_rows,
    windows,
    MinMax,
    train_one,
    predict,
    metrics,
    parse_time
)

BASE = Path(os.environ["BASE"])
PREV = Path(os.environ["PREV"])
OUT = Path(os.environ["OUT"])

DEVICES = ["esp32_gd525", "esp32_gd525_02"]
LOOKBACKS = [15, 30, 60]

SEED = 42
HORIZON = 15
PROFILE = "co2_only"
DEVICE = "cuda"

if not torch.cuda.is_available():
    raise SystemExit("CUDA tidak tersedia.")

torch.set_num_threads(2)

print("=" * 80)
print("ML-12 | RANDOM SEARCH GRU CO2-ONLY")
print("=" * 80)
print("GPU:", torch.cuda.get_device_name(0))
print("Seed:", SEED)

with (PREV / "shared_val_targets.csv").open(
    newline="", encoding="utf-8"
) as f:
    val_targets = {
        parse_time(row["target_ts_utc"])
        for row in csv.DictReader(f)
    }

if len(val_targets) != 1354:
    raise ValueError("Target validasi berbeda dari ML-11.")

space = list(itertools.product(
    [16, 32, 64],
    [1, 2],
    [32, 64],
    [0.001, 0.0005]
))

rng = random.Random(SEED)
selected = rng.sample(space, 10)

configurations = []

for i, (hidden, layers, batch, lr) in enumerate(
    selected, start=1
):
    configurations.append({
        "config_id": i,
        "hidden": hidden,
        "layers": layers,
        "batch": batch,
        "lr": lr,
        "dropout": 0.2 if layers > 1 else 0.0
    })

manifest = {
    "git_commit": subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True
    ).strip(),
    "profile": PROFILE,
    "seed": SEED,
    "horizon": HORIZON,
    "lookbacks": LOOKBACKS,
    "epochs": 100,
    "patience": 10,
    "validation_targets": len(val_targets),
    "dataset": str(BASE),
    "configurations": configurations
}

manifest_path = OUT / "configurations.json"

if manifest_path.exists():
    previous = json.loads(manifest_path.read_text())

    if previous != manifest:
        raise SystemExit(
            "Konfigurasi atau commit berubah. Gunakan folder baru."
        )
else:
    manifest_path.write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8"
    )

print("\nKOMBINASI HYPERPARAMETER")

for c in configurations:
    print(
        f"C{c['config_id']:02d} | "
        f"Hidden={c['hidden']:2d} | "
        f"Layers={c['layers']} | "
        f"Batch={c['batch']} | "
        f"LR={c['lr']} | "
        f"Dropout={c['dropout']}"
    )

results = []
counter = 0
total = len(DEVICES) * len(LOOKBACKS) * len(configurations)

start_all = time.perf_counter()

for device_id in DEVICES:

    print("\n" + "=" * 80)
    print("DEVICE:", device_id)
    print("=" * 80)

    reference = None

    for lookback in LOOKBACKS:

        path = (
            BASE
            / f"lookback_{lookback}"
            / device_id
            / PROFILE
            / "minutes.csv"
        )

        rows = load_rows(path, PROFILE)

        scaler = MinMax.fit(
            [r for r in rows if r["split"] == "train"],
            PROFILE
        )

        groups = windows(rows, lookback, HORIZON)

        train_set = groups["train"]

        val_set = [
            w for w in groups["val"]
            if w["target_ts"] in val_targets
        ]

        if {w["target_ts"] for w in val_set} != val_targets:
            raise ValueError("Timestamp validasi tidak sesuai.")

        if len(val_set) != len(val_targets):
            raise ValueError("Jumlah target validasi tidak sesuai.")

        if len(train_set) < 30:
            raise ValueError("Training windows terlalu sedikit.")

        actual = [w["y"] for w in val_set]
        persistence = [w["persistence"] for w in val_set]

        paired = [
            (w["target_ts"], w["y"], w["persistence"])
            for w in val_set
        ]

        if reference is None:
            reference = paired
        elif reference != paired:
            raise ValueError("Target antar-lookback berbeda.")

        baseline = metrics(actual, persistence)

        print(f"\nLOOKBACK {lookback} MENIT")
        print(f"Train windows : {len(train_set):,}")
        print(f"Val windows   : {len(val_set):,}")
        print(f"Baseline RMSE : {baseline['RMSE_ppm']:.4f}")

        for c in configurations:

            counter += 1

            folder = (
                OUT
                / device_id
                / f"lookback_{lookback}"
                / f"config_{c['config_id']:02d}"
            )

            folder.mkdir(parents=True, exist_ok=True)

            result_file = folder / "metrics.json"
            checkpoint = folder / "checkpoint.pt"

            if result_file.exists() and checkpoint.exists():
                result = json.loads(result_file.read_text())
                results.append(result)

                print(
                    f"[{counter:02d}/{total}] "
                    f"C{c['config_id']:02d} sudah selesai."
                )
                continue

            torch.cuda.reset_peak_memory_stats()
            torch.cuda.synchronize()

            start = time.perf_counter()

            model = train_one(
                train_windows=train_set,
                val_windows=val_set,
                scaler=scaler,
                hidden=c["hidden"],
                layers=c["layers"],
                epochs=100,
                patience=10,
                batch=c["batch"],
                learning_rate=c["lr"],
                seed=SEED,
                device=DEVICE
            )

            torch.cuda.synchronize()

            duration = time.perf_counter() - start

            predictions = predict(
                model,
                val_set,
                scaler,
                DEVICE
            )

            score = metrics(actual, predictions)

            if not math.isfinite(score["RMSE_ppm"]):
                raise ValueError("RMSE tidak valid.")

            improvement = (
                (baseline["RMSE_ppm"] - score["RMSE_ppm"])
                / baseline["RMSE_ppm"] * 100
            )

            best_epoch = min(
                model["history"],
                key=lambda x: x["val_RMSE_ppm"]
            )["epoch"]

            result = {
                "device": device_id,
                "lookback": lookback,
                **c,
                "seed": SEED,
                "train_windows": len(train_set),
                "val_windows": len(val_set),
                "epochs_used": len(model["history"]),
                "best_epoch": best_epoch,
                "baseline_RMSE": baseline["RMSE_ppm"],
                "MAE": score["MAE_ppm"],
                "RMSE": score["RMSE_ppm"],
                "R2": score["R2"],
                "improvement_pct": improvement,
                "seconds": duration,
                "peak_gpu_mib":
                    torch.cuda.max_memory_allocated() / 1024**2
            }

            torch.save(
                {
                    "state_dict": {
                        k: v.detach().cpu()
                        for k, v in model["state_dict"].items()
                    },
                    "scaler": scaler.as_dict(),
                    "input_size": model["input_size"],
                    "profile": PROFILE,
                    "horizon": HORIZON,
                    "lookback": lookback,
                    "seed": SEED,
                    **c
                },
                checkpoint
            )

            (folder / "history.json").write_text(
                json.dumps(model["history"], indent=2),
                encoding="utf-8"
            )

            result_file.write_text(
                json.dumps(result, indent=2),
                encoding="utf-8"
            )

            results.append(result)

            print(
                f"[{counter:02d}/{total}] "
                f"C{c['config_id']:02d} | "
                f"H={c['hidden']:2d} | "
                f"L={c['layers']} | "
                f"B={c['batch']} | "
                f"LR={c['lr']:.4f} | "
                f"RMSE={score['RMSE_ppm']:.3f} | "
                f"Gain={improvement:+.2f}% | "
                f"{duration:.2f}s"
            )

            del model
            torch.cuda.empty_cache()

if len(results) != total:
    raise RuntimeError("Jumlah eksperimen belum lengkap.")

with (OUT / "summary.csv").open(
    "w", newline="", encoding="utf-8"
) as f:

    writer = csv.DictWriter(
        f, fieldnames=list(results[0].keys())
    )

    writer.writeheader()
    writer.writerows(results)

best_models = {}

print("\n" + "=" * 100)
print("RINGKASAN KONFIGURASI TERBAIK PER LOOKBACK")
print("=" * 100)

for device_id in DEVICES:

    print(f"\n{device_id}")

    device_results = [
        r for r in results
        if r["device"] == device_id
    ]

    for lookback in LOOKBACKS:

        candidates = [
            r for r in device_results
            if r["lookback"] == lookback
        ]

        best = min(candidates, key=lambda r: r["RMSE"])

        print(
            f"Window={lookback:2d} | "
            f"C{best['config_id']:02d} | "
            f"H={best['hidden']:2d} | "
            f"L={best['layers']} | "
            f"B={best['batch']} | "
            f"LR={best['lr']:.4f} | "
            f"MAE={best['MAE']:.3f} | "
            f"RMSE={best['RMSE']:.3f} | "
            f"R2={best['R2']:.4f} | "
            f"Gain={best['improvement_pct']:+.2f}%"
        )

    best_models[device_id] = min(
        device_results,
        key=lambda r: r["RMSE"]
    )

(OUT / "best_models.json").write_text(
    json.dumps(best_models, indent=2),
    encoding="utf-8"
)

print("\n" + "=" * 80)
print("KONFIGURASI TERBAIK BERDASARKAN VALIDASI")
print("=" * 80)

print(json.dumps(best_models, indent=2))

print(f"\nTotal eksperimen : {len(results)}")
print(f"Total waktu      : {time.perf_counter()-start_all:.2f} detik")
print(f"Direktori hasil  : {OUT}")
print("ML-12 SELESAI")
