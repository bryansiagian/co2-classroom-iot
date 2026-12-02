#!/usr/bin/env python3
"""Eksperimen E0 (persistence), E1 (GRU CO2-only), E2 (GRU multivariat).

Hanya target CO2 terukur pada t+15; timestamp val/test identik untuk E0-E2.
GRU dipilih dengan RMSE VALIDASI; TEST tidak dipakai untuk memilih konfigurasi.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

FEATURES = {"co2_only": ("co2_ppm",), "multivariate": ("co2_ppm", "temp_in_c", "hum_in_pct", "pir")}
PROFILES = ("co2_only", "multivariate")


def parse_time(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamp tanpa zona waktu")
    return dt.astimezone(timezone.utc)


def metrics(actual: list[float], predicted: list[float]) -> dict:
    if len(actual) != len(predicted) or not actual:
        raise ValueError("Panjang aktual dan prediksi harus sama dan tidak kosong")
    n = len(actual)
    square = sum((x - y) ** 2 for x, y in zip(actual, predicted))
    mean_y = sum(actual) / n
    denom = sum((x - mean_y) ** 2 for x in actual)
    return {
        "n": n,
        "MAE_ppm": sum(abs(x - y) for x, y in zip(actual, predicted)) / n,
        "RMSE_ppm": math.sqrt(square / n),
        "R2": (1 - square / denom) if denom > 0 else None,
    }


def load_rows(path: Path, profile: str) -> list[dict]:
    result: list[dict] = []
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            features = []
            for name in FEATURES[profile]:
                value = row.get(name, "")
                try:
                    x = float(value) if value not in (None, "") else math.nan
                except (TypeError, ValueError):
                    x = math.nan
                features.append(x)
            result.append({
                "ts": parse_time(row["minute_utc"]), "split": row["split"],
                "x": tuple(features), "features_valid": row["features_valid"] == "1",
                "target_observed": row["target_observed"] == "1",
            })
    if not result:
        raise ValueError(f"CSV kosong: {path}")
    if any(b["ts"] - a["ts"] != timedelta(minutes=1) for a, b in zip(result, result[1:])):
        raise ValueError(f"Grid menit harus kontinu: {path}")
    return result


def windows(rows: list[dict], lookback: int, horizon: int) -> dict[str, list[dict]]:
    if lookback < 1 or horizon < 1:
        raise ValueError("Lookback dan horizon harus >= 1")
    out: dict[str, list[dict]] = {k: [] for k in ("train", "val", "test")}
    needed = lookback + horizon
    for i in range(len(rows) - needed + 1):
        segment = rows[i:i + needed]
        inputs = segment[:lookback]
        target = segment[-1]
        current_split = target["split"]
        if any(row["split"] != current_split for row in segment):
            continue
        if not all(row["features_valid"] for row in inputs):
            continue
        if not target["target_observed"]:
            continue
        if not all(math.isfinite(x) for row in inputs for x in row["x"]):
            continue
        if not math.isfinite(target["x"][0]):
            continue
        out[current_split].append({
            "target_ts": target["ts"],
            "origin_ts": inputs[-1]["ts"],
            "X": tuple(row["x"] for row in inputs),
            "y": target["x"][0],
            "persistence": inputs[-1]["x"][0],
        })
    return out


@dataclass
class MinMax:
    features: tuple[str, ...]
    minimum: list[float]
    scale: list[float]

    @classmethod
    def fit(cls, train_rows: list[dict], profile: str):
        data = [r["x"] for r in train_rows if r["features_valid"] and all(math.isfinite(x) for x in r["x"])]
        if not data:
            raise ValueError("Tidak ada data train valid untuk MinMax")
        cols = list(zip(*data))
        low = [min(c) for c in cols]
        spread = [(max(c) - min(c)) if max(c) - min(c) >= 1e-8 else 1.0 for c in cols]
        return cls(FEATURES[profile], low, spread)

    def x(self, values: tuple[float, ...]) -> list[float]:
        return [(v - lo) / s for v, lo, s in zip(values, self.minimum, self.scale)]

    def y(self, value: float) -> float:
        return (value - self.minimum[0]) / self.scale[0]

    def inv(self, value: float) -> float:
        return value * self.scale[0] + self.minimum[0]

    def as_dict(self):
        return {"type": "minmax", "features": list(self.features), "data_min": self.minimum,
                "data_range": self.scale, "fitted_on": "train_only"}


def train_one(train_windows: list[dict], val_windows: list[dict], scaler: MinMax,
              hidden: int, layers: int, epochs: int, patience: int, batch: int,
              learning_rate: float, seed: int, device: str, *, initial_state: dict | None = None):
    import numpy as np
    import torch
    from torch import nn
    from torch.utils.data import DataLoader, TensorDataset

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    class GRU(nn.Module):
        def __init__(self):
            super().__init__()
            self.gru = nn.GRU(
                input_size=len(scaler.features), hidden_size=hidden,
                num_layers=layers, batch_first=True,
                dropout=0.2 if layers > 1 else 0.0,
            )
            self.head = nn.Linear(hidden, 1)

        def forward(self, x):
            state, _ = self.gru(x)
            return self.head(state[:, -1]).squeeze(-1)

    def tensorize(samples):
        x = np.asarray([[scaler.x(v) for v in w["X"]] for w in samples], dtype="float32")
        y = np.asarray([scaler.y(w["y"]) for w in samples], dtype="float32")
        return torch.from_numpy(x), torch.from_numpy(y)

    net = GRU().to(device)
    if initial_state is not None:
        net.load_state_dict(initial_state)
    Xtr, Ytr = tensorize(train_windows)
    Xval, _ = tensorize(val_windows)
    Xval = Xval.to(device)
    val_actual = [w["y"] for w in val_windows]
    loader = DataLoader(TensorDataset(Xtr, Ytr), batch_size=batch, shuffle=True)
    opt = torch.optim.Adam(net.parameters(), lr=learning_rate)
    loss_fn = nn.MSELoss()
    best, best_state, no_improve = float("inf"), None, 0
    history = []
    for epoch in range(1, epochs + 1):
        net.train()
        total, n = 0.0, 0
        for xb, yb in loader:
            xb, yb = xb.to(device), yb.to(device)
            opt.zero_grad()
            loss = loss_fn(net(xb), yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            opt.step()
            total += loss.item() * len(yb)
            n += len(yb)
        net.eval()
        with torch.no_grad():
            pred = net(Xval).cpu().tolist()
        val_rmse = metrics(val_actual, [scaler.inv(v) for v in pred])["RMSE_ppm"]
        history.append({"epoch": epoch, "train_loss_scaled": total / max(n, 1), "val_RMSE_ppm": val_rmse})
        if val_rmse < best - 1e-6:
            best, best_state, no_improve = val_rmse, copy.deepcopy(net.state_dict()), 0
        else:
            no_improve += 1
            if no_improve >= patience:
                break
    if best_state is None:
        raise RuntimeError("Training tidak menghasilkan checkpoint")
    return {"state_dict": best_state, "val_RMSE_ppm": best, "history": history,
            "hidden": hidden, "layers": layers, "input_size": len(scaler.features)}


def predict(state: dict, samples: list[dict], scaler: MinMax, device: str) -> list[float]:
    import numpy as np
    import torch
    from torch import nn

    class GRU(nn.Module):
        def __init__(self):
            super().__init__()
            self.gru = nn.GRU(len(scaler.features), state["hidden"],
                              num_layers=state["layers"], batch_first=True,
                              dropout=0.2 if state["layers"] > 1 else 0.)
            self.head = nn.Linear(state["hidden"], 1)

        def forward(self, x):
            out, _ = self.gru(x)
            return self.head(out[:, -1]).squeeze(-1)

    net = GRU().to(device)
    net.load_state_dict(state["state_dict"])
    net.eval()
    output: list[float] = []
    with torch.no_grad():
        for i in range(0, len(samples), 1024):
            values = np.asarray([[scaler.x(v) for v in w["X"]] for w in samples[i:i+1024]], dtype="float32")
            pred = net(torch.from_numpy(values).to(device)).cpu().tolist()
            output.extend(scaler.inv(float(p)) for p in pred)
    return output


def run(input_dir: Path, output_dir: Path, lookbacks: list[int], hiddens: list[int],
        horizon: int = 15, epochs: int = 60, patience: int = 8, batch: int = 128,
        lr: float = 0.001, seed: int = 42, device: str = "cpu", min_windows: int = 30,
        layers: int = 1) -> dict:
    import torch
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA tidak tersedia: gunakan --device cpu")
    if any(n < 1 for n in lookbacks + hiddens) or min_windows < 1:
        raise ValueError("Lookback, hidden, dan min_windows harus >= 1")
    raw = {p: load_rows(input_dir / p / "minutes.csv", p) for p in PROFILES}
    for a, b in zip(raw["co2_only"], raw["multivariate"]):
        if a["ts"] != b["ts"] or a["split"] != b["split"]:
            raise ValueError("Dataset profil tidak memiliki timestamp/split yang sama")
        if a["target_observed"] != b["target_observed"]:
            raise ValueError("Label harus berasal dari agregasi CO2 yang identik")
        if a["target_observed"] and abs(a["x"][0] - b["x"][0]) > 1e-5:
            raise ValueError("Nilai label CO2 kedua profil berbeda")

    candidates = {(p, n): windows(raw[p], n, horizon) for p in PROFILES for n in lookbacks}
    common: dict[str, set[datetime]] = {}
    for split in ("val", "test"):
        sets = [{w["target_ts"] for w in candidates[(p, n)][split]} for p in PROFILES for n in lookbacks]
        common[split] = set.intersection(*sets)
        if len(common[split]) < min_windows:
            raise ValueError(f"Hanya {len(common[split])} target bersama pada {split} (minimal {min_windows}); lanjutkan koleksi data / periksa gap")
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    selected: dict[str, dict] = {}

    for profile in PROFILES:
        scaler = MinMax.fit([r for r in raw[profile] if r["split"] == "train"], profile)
        best = None
        for lookback in lookbacks:
            sets = candidates[(profile, lookback)]
            train_set = sets["train"]
            val_set = [w for w in sets["val"] if w["target_ts"] in common["val"]]
            if len(train_set) < min_windows:
                raise ValueError(f"Training windows {profile} N={lookback} hanya {len(train_set)}")
            for hidden in hiddens:
                trained = train_one(train_set, val_set, scaler, hidden, layers,
                                    epochs, patience, batch, lr, seed, device)
                trial = {"profile": profile, "lookback": lookback, "hidden": hidden,
                         "layers": layers, "val_RMSE_ppm": trained["val_RMSE_ppm"],
                         "epochs_used": len(trained["history"]),
                         "train_windows": len(train_set), "val_windows": len(val_set)}
                results.append(trial)
                trial_dir = output_dir / "history"
                trial_dir.mkdir(parents=True, exist_ok=True)
                with (trial_dir / f"{profile}_N{lookback}_H{hidden}.csv").open("w", newline="", encoding="utf-8") as fp:
                    writer = csv.DictWriter(fp, ("epoch", "train_loss_scaled", "val_RMSE_ppm"))
                    writer.writeheader()
                    writer.writerows(trained["history"])
                if best is None or trained["val_RMSE_ppm"] < best["val_RMSE_ppm"]:
                    best = {**trial, "state_dict": trained["state_dict"], "scaler": scaler}
        assert best is not None
        selected[profile] = best
        model_dir = output_dir / "models" / profile
        model_dir.mkdir(parents=True, exist_ok=True)
        checkpoint = {"state_dict": best["state_dict"], "architecture": "GRU-single-t15",
                      "profile": profile, "lookback": best["lookback"], "horizon": horizon,
                      "hidden": best["hidden"], "layers": layers, "scaler": scaler.as_dict(),
                      "seed": seed, "val_RMSE_ppm": best["val_RMSE_ppm"]}
        torch.save(checkpoint, model_dir / "checkpoint.pt")
        (model_dir / "meta.json").write_text(json.dumps({k: v for k, v in checkpoint.items() if k != "state_dict"}, indent=2), encoding="utf-8")

    # Satu target test bersama untuk semua konfigurasi.
    first_profile = "co2_only"
    index = {w["target_ts"]: w for w in candidates[(first_profile, selected[first_profile]["lookback"])]["test"]}
    shared_time = sorted(common["test"])
    actual = [index[ts]["y"] for ts in shared_time]
    baseline = [index[ts]["persistence"] for ts in shared_time]
    predictions = {}
    for profile in PROFILES:
        best = selected[profile]
        series = {w["target_ts"]: w for w in candidates[(profile, best["lookback"])]["test"]}
        ordered = [series[ts] for ts in shared_time]
        predictions[profile] = predict(best, ordered, best["scaler"], device)
        if any(abs(x["y"] - a) > 1e-5 for x, a in zip(ordered, actual)):
            raise ValueError("Ketidaksesuaian nilai target pada evaluasi")

    result = {
        "horizon": horizon, "seed": seed, "device": device,
        "test_targets_identical": True, "test_target_count": len(shared_time),
        "validation_target_count": len(common["val"]),
        "selected_on": "validation_RMSE_ppm_ONLY",
        "E0_persistence": metrics(actual, baseline),
        "E1_GRU_co2_only": metrics(actual, predictions["co2_only"]),
        "E2_GRU_multivariate": metrics(actual, predictions["multivariate"]),
        "best_configurations": {p: {k: v for k, v in selected[p].items() if k not in ("state_dict", "scaler")} for p in PROFILES},
        "note": "development until period >=4 weeks and data provenance are verified",
    }
    with (output_dir / "predictions_test.csv").open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(("target_utc", "actual_co2_ppm", "E0_persistence_ppm", "E1_gru_co2_only_ppm", "E2_gru_multivariate_ppm"))
        for i, ts in enumerate(shared_time):
            writer.writerow((ts.isoformat().replace("+00:00", "Z"), actual[i], baseline[i],
                             predictions["co2_only"][i], predictions["multivariate"][i]))
    with (output_dir / "trials.csv").open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    (output_dir / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir", type=Path, required=True, help="Output prepare.py untuk satu device")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--lookbacks", nargs="+", type=int, default=[15, 30, 60])
    ap.add_argument("--hidden", nargs="+", type=int, default=[32, 64])
    ap.add_argument("--horizon", type=int, default=15)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=8)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=.001)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    ap.add_argument("--min-windows", type=int, default=30)
    ap.add_argument("--layers", type=int, default=1)
    args = ap.parse_args()
    result = run(args.input_dir, args.out, args.lookbacks, args.hidden, args.horizon,
                 args.epochs, args.patience, args.batch, args.lr, args.seed,
                 args.device, args.min_windows, args.layers)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
