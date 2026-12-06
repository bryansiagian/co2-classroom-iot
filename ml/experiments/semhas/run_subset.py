import ast
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

ROOT = Path(os.environ["SEMHAS_E2_OUT"])
BASE = Path(__file__).resolve().with_name("run_e01.py")
DB = Path.home() / "gd525-experiments/audit_semhas_20261205_152547_836451/snapshot.db"
START = "2026-11-09T17:58:00+07:00"
END = "2026-11-24T00:00:00+07:00"
HORIZON = 15
WINDOWS = (15, 30, 60)
SEEDS = (42, 43, 44, 45, 46)
MAX_EPOCHS = 100
PATIENCE = 10

if not torch.cuda.is_available():
    raise SystemExit("CUDA tidak tersedia. Aktifkan lingkungan GPU.")
device = torch.device("cuda:0")
torch.set_num_threads(2)

# Ambil kombinasi hiperparameter dan fungsi pelatihan dari skrip yang sudah digunakan.
# Blok eksperimen periode penuh tidak ikut dijalankan.
tree = ast.parse(BASE.read_text(encoding="utf-8"))
config_nodes = [
    node for node in tree.body
    if isinstance(node, ast.Assign)
    and any(isinstance(target, ast.Name) and target.id == "CONFIGS"
            for target in node.targets)
]
function_names = {"metrics", "fit", "predict"}
function_nodes = [
    node for node in tree.body
    if isinstance(node, ast.FunctionDef) and node.name in function_names
]
if len(config_nodes) != 1 or {node.name for node in function_nodes} != function_names:
    raise SystemExit("Struktur run_e01.py berbeda dari skrip periode penuh yang digunakan.")
CONFIGS = ast.literal_eval(config_nodes[0].value)
if len(CONFIGS) != 10:
    raise SystemExit("Jumlah kombinasi hiperparameter pada run_e01.py bukan 10.")
exec(compile(ast.Module(body=function_nodes, type_ignores=[]), str(BASE), "exec"))

query = """
SELECT strftime('%Y-%m-%dT%H:%M:00Z', received_at) AS minute_utc,
       AVG(co2_ppm) AS co2_ppm,
       AVG(CASE WHEN temp_in_c IS NOT NULL AND hum_in_pct IS NOT NULL
                    AND COALESCE(quality_flags, '') NOT LIKE '%temp_d2_hour_imputed%'
                    AND COALESCE(quality_flags, '') NOT LIKE '%rh_d2_hour_imputed%'
                THEN temp_in_c END) AS suhu,
       AVG(CASE WHEN temp_in_c IS NOT NULL AND hum_in_pct IS NOT NULL
                    AND COALESCE(quality_flags, '') NOT LIKE '%temp_d2_hour_imputed%'
                    AND COALESCE(quality_flags, '') NOT LIKE '%rh_d2_hour_imputed%'
                THEN hum_in_pct END) AS rh,
       MAX(CASE WHEN pir IN (0, 1) THEN pir END) AS pir
FROM sensor_reading
WHERE room_id = 'gd525' AND device_id = 'esp32_gd525'
  AND julianday(received_at) >= julianday(?)
  AND julianday(received_at) < julianday(?)
GROUP BY minute_utc
"""
with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as conn:
    observed = pd.read_sql_query(query, conn, params=(START, END))

observed["minute_utc"] = pd.to_datetime(observed["minute_utc"], utc=True)
grid = pd.date_range(START, END, freq="min", inclusive="left").tz_convert("UTC")
features = observed.set_index("minute_utc").reindex(grid).to_numpy(dtype=np.float64)
values = features[:, 0]

n = len(grid)
train_end = n * 70 // 100
val_end = n * 85 // 100
splits = {"latih": (0, train_end), "validasi": (train_end, val_end), "uji": (val_end, n)}

def sample_indices(split, window):
    start, stop = splits[split]
    origins = np.arange(start + window - 1, stop - HORIZON)
    inputs = origins[:, None] - np.arange(window - 1, -1, -1)
    targets = origins + HORIZON
    keep = np.isfinite(features[inputs]).all(axis=(1, 2)) & np.isfinite(values[targets])
    return inputs[keep], targets[keep]

samples = {
    (split, window): sample_indices(split, window)
    for split in splits for window in WINDOWS
}
expected = {
    15: (14259, 3049, 2936),
    30: (14214, 3034, 2891),
    60: (14124, 3004, 2801),
}
for window, expected_counts in expected.items():
    actual_counts = tuple(len(samples[split, window][1]) for split in splits)
    if actual_counts != expected_counts:
        raise SystemExit(f"Sekuens jendela {window} berbeda dari audit: {actual_counts}")

common_val = samples["validasi", 60][1]
common_test = samples["uji", 60][1]
scaler_data = features[:train_end]
feature_offset = np.nanmin(scaler_data, axis=0)
feature_scale = np.nanmax(scaler_data, axis=0) - feature_offset
feature_scale[feature_scale == 0] = 1.0

# fit() dan predict() dari ML E0–E1 memakai offset/scale untuk target CO2.
offset = float(feature_offset[0])
scale = float(feature_scale[0])
input_size = 1

class GRU(nn.Module):
    def __init__(self, hidden, layers, dropout):
        super().__init__()
        self.gru = nn.GRU(
            input_size, hidden, num_layers=layers, dropout=dropout, batch_first=True
        )
        self.head = nn.Linear(hidden, 1)

    def forward(self, x):
        _, state = self.gru(x)
        return self.head(state[-1]).squeeze(-1)

def tensors(split, window, columns, common_targets=None):
    inputs, targets = samples[split, window]
    if common_targets is not None:
        keep = np.isin(targets, common_targets)
        inputs, targets = inputs[keep], targets[keep]
        if not np.array_equal(targets, common_targets):
            raise RuntimeError(f"Target {split} tidak sepadan untuk jendela {window}.")
    x = features[inputs][:, :, columns]
    x = (x - feature_offset[columns]) / feature_scale[columns]
    return (
        torch.as_tensor(x, dtype=torch.float32, device=device),
        torch.as_tensor((values[targets] - offset) / scale,
                        dtype=torch.float32, device=device),
        targets,
    )

actual = values[common_test]
persistence = values[common_test - HORIZON]
predictions = pd.DataFrame({
    "target_utc": grid[common_test],
    "actual_ppm": actual,
    "persistence_ppm": persistence,
})
results = [{"model": "E0", "seed": None, "n": len(actual), **metrics(actual, persistence)}]
summary = {
    "snapshot": str(DB),
    "start_wib": START,
    "end_exclusive_wib": END,
    "val_targets": len(common_val),
    "test_targets": len(common_test),
    "E0": metrics(actual, persistence),
}
search = []

print(f"GPU: {torch.cuda.get_device_name(device)}", flush=True)
print(f"Target bersama | validasi={len(common_val)} | uji={len(common_test)}", flush=True)

for scenario, columns in (("E1", [0]), ("E2", [0, 1, 2, 3])):
    input_size = len(columns)
    candidates = []
    for window in WINDOWS:
        xt, yt, train_targets = tensors("latih", window, columns)
        xv, _, _ = tensors("validasi", window, columns, common_val)
        for config_id, config in enumerate(CONFIGS, 1):
            _, rmse, epoch = fit(config, 42, xt, yt, xv, values[common_val])
            row = {
                "model": scenario, "lookback": window, "config_id": config_id,
                "train_targets": len(train_targets), "val_targets": len(common_val),
                "val_RMSE_ppm": rmse, "best_epoch": epoch,
            }
            candidates.append(row)
            search.append(row)
            pd.DataFrame(search).to_csv(ROOT / "validasi_search.csv", index=False)
            print(f"{scenario} [{len(candidates):02d}/30] L={window} "
                  f"C{config_id:02d} RMSE={rmse:.4f}", flush=True)

    selected = min(candidates, key=lambda row: row["val_RMSE_ppm"])
    window = selected["lookback"]
    config = CONFIGS[selected["config_id"] - 1]
    xt, yt, _ = tensors("latih", window, columns)
    xv, _, _ = tensors("validasi", window, columns, common_val)
    xu, _, _ = tensors("uji", window, columns, common_test)
    seed_metrics = []
    for seed in SEEDS:
        model, val_rmse, epoch = fit(config, seed, xt, yt, xv, values[common_val])
        pred = predict(model, xu)
        predictions[f"{scenario.lower()}_{seed}_ppm"] = pred
        scores = metrics(actual, pred)
        seed_metrics.append(scores)
        row = {"model": scenario, "seed": seed, "n": len(actual),
               "best_epoch": epoch, "val_RMSE_ppm": val_rmse, **scores}
        results.append(row)
        pd.DataFrame(results).to_csv(ROOT / "metrik_per_seed.csv", index=False)
        print(row, flush=True)

    scores = pd.DataFrame(seed_metrics)
    summary[scenario] = {
        "selected": selected,
        "config": config,
        "mean": scores.mean().to_dict(),
        "sample_sd": scores.std(ddof=1).to_dict(),
    }

predictions.to_csv(ROOT / "prediksi_uji.csv", index=False)
report = json.dumps(summary, indent=2, allow_nan=False)
(ROOT / "ringkasan.json").write_text(report + "\n", encoding="utf-8")
print(report, flush=True)
print(f"E0–E2 SUBSET SELESAI | {ROOT}", flush=True)
