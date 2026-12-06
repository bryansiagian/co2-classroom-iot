import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

ROOT = Path(os.environ["SEMHAS_E01_OUT"])
DB = (
    Path.home()
    / "gd525-experiments/audit_semhas_20261205_152547_836451/snapshot.db"
)
START = "2026-11-09T17:58:00+07:00"
END = "2026-12-05T15:25:00+07:00"
HORIZON = 15
WINDOWS = (15, 30, 60)
SEEDS = (42, 43, 44, 45, 46)
MAX_EPOCHS = 100
PATIENCE = 10

# Sepuluh kombinasi ML-12, dipakai ulang untuk setiap jendela.
# Urutan nilai: hidden, layers, batch, learning rate, dropout.
CONFIGS = (
    (64, 2, 32, 0.0010, 0.2),
    (16, 1, 64, 0.0005, 0.0),
    (16, 1, 32, 0.0010, 0.0),
    (32, 1, 32, 0.0010, 0.0),
    (16, 2, 64, 0.0005, 0.2),
    (64, 1, 64, 0.0005, 0.0),
    (16, 2, 32, 0.0010, 0.2),
    (64, 2, 64, 0.0010, 0.2),
    (16, 1, 64, 0.0010, 0.0),
    (32, 1, 32, 0.0005, 0.0),
)

if not torch.cuda.is_available():
    raise SystemExit("CUDA tidak tersedia. Aktifkan lingkungan GPU terlebih dahulu.")

device = torch.device("cuda:0")
torch.set_num_threads(2)
print(f"GPU: {torch.cuda.get_device_name(device)}", flush=True)

query = """
SELECT strftime('%Y-%m-%dT%H:%M:00Z', received_at) AS minute_utc,
       AVG(co2_ppm) AS co2_ppm
FROM sensor_reading
WHERE room_id = 'gd525'
  AND device_id = 'esp32_gd525'
  AND co2_ppm IS NOT NULL
  AND julianday(received_at) >= julianday(?)
  AND julianday(received_at) < julianday(?)
GROUP BY minute_utc
ORDER BY minute_utc
"""
with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as conn:
    observed = pd.read_sql_query(query, conn, params=(START, END))

grid = pd.date_range(START, END, freq="min", inclusive="left", tz=None).tz_convert("UTC")
observed["minute_utc"] = pd.to_datetime(observed["minute_utc"], utc=True)
values = observed.set_index("minute_utc")["co2_ppm"].reindex(grid).to_numpy(np.float64)
if len(grid) != 37287 or np.isfinite(values).sum() != 37114:
    raise SystemExit("Jumlah interval atau menit CO2 tidak cocok dengan audit snapshot.")

n = len(values)
train_end = n * 70 // 100
val_end = n * 85 // 100
splits = {
    "latih": (0, train_end),
    "validasi": (train_end, val_end),
    "uji": (val_end, n),
}
for name, (start, end) in splits.items():
    print(
        f"{name}: {grid[start].tz_convert('Asia/Jakarta')} hingga "
        f"{grid[end-1].tz_convert('Asia/Jakarta')} | {end-start} interval",
        flush=True,
    )

# Skala min-max dipasang hanya pada data latih.
train_values = values[:train_end]
offset = float(np.nanmin(train_values))
scale = float(np.nanmax(train_values) - offset)
if scale <= 0:
    raise SystemExit("Rentang CO2 data latih tidak valid.")

def samples(split, window):
    start, end = splits[split]
    origins = np.arange(start + window - 1, end - HORIZON)
    inputs = values[origins[:, None] - np.arange(window - 1, -1, -1)]
    targets = origins + HORIZON
    valid = np.isfinite(inputs).all(axis=1) & np.isfinite(values[targets])
    return inputs[valid], targets[valid]

def tensors(inputs, targets):
    x = torch.as_tensor(
        ((inputs - offset) / scale).astype(np.float32), device=device
    ).unsqueeze(-1)
    y = torch.as_tensor(
        ((values[targets] - offset) / scale).astype(np.float32), device=device
    )
    return x, y

def metrics(actual, predicted):
    error = actual - predicted
    variance = np.square(actual - actual.mean()).sum()
    return {
        "MAE_ppm": float(np.abs(error).mean()),
        "RMSE_ppm": float(np.sqrt(np.square(error).mean())),
        "R2": float(1 - np.square(error).sum() / variance) if variance > 0 else None,
    }

class GRU(nn.Module):
    def __init__(self, hidden, layers, dropout):
        super().__init__()
        self.gru = nn.GRU(
            1, hidden, num_layers=layers, dropout=dropout, batch_first=True
        )
        self.head = nn.Linear(hidden, 1)

    def forward(self, x):
        _, state = self.gru(x)
        return self.head(state[-1]).squeeze(-1)

def fit(config, seed, x_train, y_train, x_val, actual_val):
    hidden, layers, batch, lr, dropout = config
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    model = GRU(hidden, layers, dropout).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    loss_fn = nn.MSELoss()
    best_rmse = float("inf")
    best_epoch = 0
    best_state = None

    for epoch in range(1, MAX_EPOCHS + 1):
        model.train()
        order = torch.randperm(len(x_train), device=device)
        for indices in order.split(batch):
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(x_train[indices]), y_train[indices])
            loss.backward()
            optimizer.step()

        preds = predict(model, x_val)
        rmse = metrics(actual_val, preds)["RMSE_ppm"]
        if rmse < best_rmse:
            best_rmse = rmse
            best_epoch = epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        if epoch - best_epoch >= PATIENCE:
            break

    if best_state is None:
        raise RuntimeError("Pelatihan tidak menghasilkan RMSE validasi yang valid.")
    model.load_state_dict(best_state)
    return model, best_rmse, best_epoch

def predict(model, x):
    model.eval()
    with torch.inference_mode():
        scaled = torch.cat([model(batch) for batch in x.split(1024)]).cpu().numpy()
    return scaled.astype(np.float64) * scale + offset

# Irisan target validasi untuk membandingkan ketiga panjang jendela secara adil.
common_val = samples("validasi", max(WINDOWS))[1]
if not len(common_val):
    raise SystemExit("Tidak ada target validasi bersama.")
print(f"Target validasi bersama: {len(common_val)}", flush=True)

search = []
for window in WINDOWS:
    x_train, train_targets = samples("latih", window)
    x_val, val_targets = samples("validasi", window)
    keep = np.isin(val_targets, common_val)
    xt, yt = tensors(x_train, train_targets)
    xv, _ = tensors(x_val[keep], val_targets[keep])
    actual_val = values[val_targets[keep]]

    for config_id, config in enumerate(CONFIGS, 1):
        _, rmse, epoch = fit(config, 42, xt, yt, xv, actual_val)
        row = {
            "lookback": window, "config_id": config_id,
            "train_targets": len(train_targets), "val_targets": len(actual_val),
            "val_RMSE_ppm": rmse, "best_epoch": epoch,
        }
        search.append(row)
        pd.DataFrame(search).to_csv(ROOT / "validasi_search.csv", index=False)
        print(f"[{len(search):02d}/30] L={window} C{config_id:02d} RMSE={rmse:.4f}", flush=True)

best = min(search, key=lambda row: row["val_RMSE_ppm"])
window = best["lookback"]
config = CONFIGS[best["config_id"] - 1]
print(f"Terpilih: {best} | konfigurasi={config}", flush=True)

x_train, train_targets = samples("latih", window)
x_val, val_targets = samples("validasi", window)
x_test, test_targets = samples("uji", window)
if not len(test_targets):
    raise SystemExit("Tidak ada target uji yang memenuhi syarat.")

keep = np.isin(val_targets, common_val)
xt, yt = tensors(x_train, train_targets)
xv, _ = tensors(x_val[keep], val_targets[keep])
xu, _ = tensors(x_test, test_targets)

actual = values[test_targets]
persistence = values[test_targets - HORIZON]
predictions = pd.DataFrame({
    "target_utc": grid[test_targets],
    "actual_ppm": actual,
    "persistence_ppm": persistence,
})
results = [{
    "model": "E0", "seed": None, "n": len(actual),
    **metrics(actual, persistence),
}]

for seed in SEEDS:
    model, val_rmse, epoch = fit(config, seed, xt, yt, xv, values[val_targets[keep]])
    preds = predict(model, xu)
    predictions[f"gru_{seed}_ppm"] = preds
    result = {
        "model": "E1", "seed": seed, "n": len(actual),
        "best_epoch": epoch, "val_RMSE_ppm": val_rmse,
        **metrics(actual, preds),
    }
    results.append(result)
    pd.DataFrame(results).to_csv(ROOT / "metrik_per_seed.csv", index=False)
    torch.save(
        {"state_dict": {k: v.cpu() for k, v in model.state_dict().items()},
         "config": config, "lookback": window, "horizon": HORIZON,
         "offset": offset, "scale": scale, "seed": seed},
        ROOT / f"e1_seed_{seed}.pt",
    )
    print(result, flush=True)

predictions.to_csv(ROOT / "prediksi_uji.csv", index=False)
metric_names = ["MAE_ppm", "RMSE_ppm", "R2"]
per_seed = pd.DataFrame(results[1:])[metric_names]
summary = {
    "snapshot": str(DB),
    "start_wib": START,
    "end_exclusive_wib": END,
    "selected": best,
    "config": config,
    "test_targets": len(actual),
    "actual_test_ge_1000": int((actual >= 1000).sum()),
    "E0_persistence": {k: results[0][k] for k in metric_names},
    "E1_mean": per_seed.mean().to_dict(),
    "E1_sd_sample": per_seed.std(ddof=1).to_dict(),
}
(ROOT / "ringkasan.json").write_text(
    json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
)
print(json.dumps(summary, indent=2), flush=True)
print(f"E0–E1 SELESAI | {ROOT}", flush=True)
