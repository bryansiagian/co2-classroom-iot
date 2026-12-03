"""T1 zero-shot dan T2 fine-tune: checkpoint device 1 -> data device 2.

Scaler SELALU dari checkpoint (statistik train device 1), tidak di-fit ulang.
Epoch fine-tune dipilih dari validasi device 2, bukan test.
"""
from __future__ import annotations
import argparse, copy, csv, json, random
from pathlib import Path

import torch
from torch import nn

from train_gru import (PROFILE_FEATURES, StandardScaler, evaluate, load_minutes,
                       make_windows, parse_utc, split_by_fixed_boundaries)


class GRURegressor(nn.Module):
    def __init__(self, n_in, hidden):
        super().__init__()
        self.gru = nn.GRU(input_size=n_in, hidden_size=hidden, num_layers=1, batch_first=True)
        self.head = nn.Linear(hidden, 1)

    def forward(self, x):
        out, _ = self.gru(x)
        return self.head(out[:, -1, :]).squeeze(-1)


def to_tensors(windows, sc, device):
    X = torch.tensor([[sc.transform(r) for r in w[0]] for w in windows],
                     dtype=torch.float32, device=device)
    y = torch.tensor([(w[1] - sc.means[0]) / sc.stds[0] for w in windows],
                     dtype=torch.float32, device=device)
    return X, y


def predict_ppm(model, X, sc):
    model.eval()
    with torch.no_grad():
        p = model(X).cpu().tolist()
    return [v * sc.stds[0] + sc.means[0] for v in p]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("zeroshot", "finetune"), required=True)
    ap.add_argument("--checkpoint", required=True, help="gru_checkpoint.pt device 1")
    ap.add_argument("--target-input", required=True, help="all_minutes CSV device tujuan")
    ap.add_argument("--train-end", required=True, help="UTC, contoh 2026-12-01T00:00:00+00:00")
    ap.add_argument("--val-end", required=True, help="UTC; awal periode uji = setelah ini")
    ap.add_argument("--test-end", default=None, help="UTC; batas akhir uji (opsional)")
    ap.add_argument("--output", required=True)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--patience", type=int, default=5)
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--freeze-gru", action="store_true", help="latih head saja")
    ap.add_argument("--min-windows", type=int, default=100)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    a = ap.parse_args()

    device = torch.device(a.device)
    random.seed(a.seed)
    torch.manual_seed(a.seed)

    ck = torch.load(a.checkpoint, map_location=device, weights_only=False)
    features = tuple(ck["features"])
    profile = next(k for k, v in PROFILE_FEATURES.items() if tuple(v) == features)
    s = ck["scaler"]
    sc = StandardScaler(s["mean"], s["std"], tuple(s["features"]))
    lookback, horizon = ck["lookback"], ck["horizon"]

    model = GRURegressor(len(features), ck["hidden_size"]).to(device)
    model.load_state_dict(ck["state_dict"])

    rows = load_minutes(Path(a.target_input), profile=profile)
    parts = split_by_fixed_boundaries(rows, parse_utc(a.train_end), parse_utc(a.val_end))
    if a.test_end:
        te = parse_utc(a.test_end)
        parts["test"] = [r for r in parts["test"] if r["ts"] <= te]
    win = {k: make_windows(v, lookback, horizon) for k, v in parts.items()}
    counts = {k: len(v) for k, v in win.items()}
    print("windows:", counts)
    if counts["test"] < 1:
        raise SystemExit("Tidak ada window uji. Cek --val-end / --test-end.")

    Xte, _ = to_tensors(win["test"], sc, device)
    epochs_used = 0
    if a.mode == "finetune":
        if counts["train"] < a.min_windows or counts["val"] < a.min_windows:
            raise SystemExit(f"Window train/val < {a.min_windows}: {counts}. "
                             "Data terlalu sedikit untuk fine-tune.")
        Xtr, ytr = to_tensors(win["train"], sc, device)
        Xva, yva = to_tensors(win["val"], sc, device)
        if a.freeze_gru:
            for p in model.gru.parameters():
                p.requires_grad = False
        opt = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=a.lr)
        crit = nn.MSELoss()
        best, best_state, bad = float("inf"), copy.deepcopy(model.state_dict()), 0
        for ep in range(a.epochs):
            model.train()
            for ix in torch.randperm(len(Xtr), device=device).split(a.batch_size):
                opt.zero_grad()
                crit(model(Xtr[ix]), ytr[ix]).backward()
                opt.step()
            model.eval()
            with torch.no_grad():
                vl = crit(model(Xva), yva).item()
            epochs_used = ep + 1
            if vl < best - 1e-7:
                best, best_state, bad = vl, copy.deepcopy(model.state_dict()), 0
            else:
                bad += 1
                if bad >= a.patience:
                    break
        model.load_state_dict(best_state)

    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    pred = predict_ppm(model, Xte, sc)
    y_true = [w[1] for w in win["test"]]
    report = {
        "mode": a.mode, "checkpoint": str(Path(a.checkpoint).resolve()),
        "target_input": str(Path(a.target_input).resolve()), "profile": profile,
        "boundaries": {"train_end": a.train_end, "val_end": a.val_end, "test_end": a.test_end},
        "windows": counts, "epochs_trained": epochs_used, "freeze_gru": a.freeze_gru,
        "scaler": "dari checkpoint (train device 1)",
        "persistence_test": evaluate(y_true, [w[4] for w in win["test"]]),
        "GRU_test": evaluate(y_true, pred),
    }
    (out / "transfer_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (out / "test_predictions.csv").open("w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["target_utc", "actual_co2_ppm", "predicted_co2_ppm", "persistence_co2_ppm"])
        for w, p in zip(win["test"], pred):
            wr.writerow([w[3].isoformat().replace("+00:00", "Z"), w[1], p, w[4]])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()