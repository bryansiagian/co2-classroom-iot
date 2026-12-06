#!/usr/bin/env python3
"""ML-13 GD 525. Jalankan --check atau --run di H200 dalam .venv-ml-gpu.
Eksperimen awal pada snapshot ML-10 tanggal 4 Desember 2026.
Semua berkas baru berada di luar repository dan model operasional.
"""
import argparse
import csv
import fcntl
import hashlib
import json
import math
from pathlib import Path
import statistics as stats
import subprocess
import sys

HOME = Path.home()
REPO = Path(__file__).resolve().parents[3]
ROOT = HOME / "gd525-experiments"
AUDIT = ROOT / "audit_20261204"
ML11 = ROOT / "ml11_lookback_20261204"
ML12 = ROOT / "ml12_random_search_20261204"
OUT = ROOT / "ml13_five_seeds_20261204"
sys.path.insert(0, str(REPO / "ml/pipeline"))
from train import MinMax, load_rows, metrics, parse_time, predict, train_one, windows

SEEDS = [42, 43, 44, 45, 46]
LOOKBACK = HORIZON = 15
PROFILE = "co2_only"
CONFIG = {
    "esp32_gd525": dict(config_id=4, hidden=32, layers=1, batch=32, lr=0.001, dropout=0.0),
    "esp32_gd525_02": dict(config_id=2, hidden=16, layers=1, batch=64, lr=0.0005, dropout=0.0)
}
NVAL, NTEST = 1354, 1308
KEYS = ["MAE_ppm", "RMSE_ppm", "R2"]

def require(ok, text):
    if not ok:
        raise SystemExit("BERHENTI — " + text)

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def read(p):
    return json.loads(p.read_text(encoding="utf-8"))

def write(p, obj):
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(p)

def table(p, rows):
    tmp = p.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    tmp.replace(p)

def targets(p, count):
    with p.open(encoding="utf-8", newline="") as f:
        ts = [parse_time(row["target_ts_utc"]) for row in csv.DictReader(f)]
    require(len(ts) == count and ts == sorted(set(ts)), f"Periksa isi {p}")
    return ts

def prepare():
    meta = read(ML12 / "configurations.json")
    best = read(ML12 / "best_models.json")
    for k, v in dict(profile=PROFILE, horizon=15, seed=42, epochs=100,
                     patience=10, validation_targets=NVAL).items():
        require(meta.get(k) == v, f"Konfigurasi ML-12 berbeda untuk {k}")
    code = REPO / "ml/pipeline/train.py"
    original = subprocess.check_output(["git", "-C", str(REPO), "show",
                                        meta["git_commit"] + ":ml/pipeline/train.py"])
    require(code.read_bytes() == original, "train.py berbeda dari versi ML-12. Periksa git diff.")
    inputs = [code, ML12/"best_models.json", ML12/"configurations.json"]
    times = {}
    for split, n in [("val", NVAL), ("test", NTEST)]:
        p = ML11 / f"shared_{split}_targets.csv"
        times[split] = targets(p, n)
        inputs.append(p)
    require(times["val"][-1] < times["test"][0], "Batas validasi dan uji bertumpang tindih.")
    data = {}
    ref = None
    for d, c in CONFIG.items():
        expected = dict(c, lookback=LOOKBACK, seed=42, val_windows=NVAL)
        require(all(best[d].get(k) == v for k,v in expected.items()), f"Pemenang ML-12 berbeda untuk {d}")
        p = AUDIT / "lookback_15" / d / PROFILE / "minutes.csv"
        inputs.append(p)
        rows = load_rows(p, PROFILE)
        grid = [(r["ts"], r["split"]) for r in rows]
        require(ref is None or grid == ref, "Grid kedua ESP32 berbeda.")
        ref = grid
        all_w = windows(rows, LOOKBACK, HORIZON)
        require(len(all_w["train"]) == best[d]["train_windows"], f"Jumlah jendela latih berubah untuk {d}")
        for split, ts in times.items():
            idx = {w["target_ts"]: w for w in all_w[split]}
            require(set(ts) <= idx.keys(), f"Target {split} tidak lengkap untuk {d}")
            all_w[split] = [idx[t] for t in ts]
        scaler = MinMax.fit([r for r in rows if r["split"] == "train"], PROFILE)
        val = all_w["val"]
        base = metrics([w["y"] for w in val], [w["persistence"] for w in val])
        require(abs(base["RMSE_ppm"] - best[d]["baseline_RMSE"]) < 1e-5,
                f"Baseline validasi {d} tidak cocok dengan ML-12.")
        data[d] = (all_w, scaler)
        print(f"{d} C{c['config_id']:02d} | train {len(all_w['train'])} | val {len(val)} | test {len(all_w['test'])}")
    return data, dict(ml12_commit=meta["git_commit"], config=CONFIG, seeds=SEEDS,
                      epochs=100, patience=10, lookback=LOOKBACK, horizon=HORIZON,
                      profile=PROFILE, sha256={str(p):digest(p) for p in inputs},
                      script_sha256=digest(Path(__file__)))

def fit(data, torch):
    paths = {}
    for d, (groups, scaler) in data.items():
        c = CONFIG[d]
        for seed in SEEDS:
            folder = OUT / d / f"seed_{seed}"
            folder.mkdir(parents=True, exist_ok=True)
            ck, done = folder/"checkpoint.pt", folder/"done.json"
            paths[d,seed] = ck
            if done.exists() and ck.exists() and read(done)["sha256"] == digest(ck):
                print(f"{d} seed {seed} sudah lengkap, dilewati.")
                continue
            state = train_one(groups["train"], groups["val"], scaler, hidden=c["hidden"],
                              layers=c["layers"], epochs=100, patience=10, batch=c["batch"],
                              learning_rate=c["lr"], seed=seed, device="cuda")
            require(math.isfinite(state["val_RMSE_ppm"]), "RMSE validasi tidak valid.")
            state["state_dict"] = {k:t.detach().cpu() for k,t in state["state_dict"].items()}
            state.update(seed=seed, device_id=d, profile=PROFILE, scaler=scaler.as_dict(),
                         lookback=LOOKBACK, horizon=HORIZON, config=c)
            tmp = ck.with_suffix(".pt.tmp")
            torch.save(state, tmp)
            tmp.replace(ck)
            write(folder/"history.json", state["history"])
            write(done, {"sha256":digest(ck), "val_RMSE_ppm":state["val_RMSE_ppm"]})
            print(f"[{len(paths):02}/10] {d} seed {seed} | epoch {len(state['history'])} | RMSE val {state['val_RMSE_ppm']:.4f}")
            del state
            torch.cuda.empty_cache()
    return paths

def evaluate(data, paths, torch):
    # Semua konfigurasi sudah dikunci sebelum metrik uji dihitung.
    scores, summary, preds = [], [], []
    for d, (groups, scaler) in data.items():
        for split in ["val", "test"]:
            rows = groups[split]
            y = [w["y"] for w in rows]
            e0 = metrics(y, [w["persistence"] for w in rows])
            require(e0["RMSE_ppm"] > 0 and e0["R2"] is not None, "Baseline konstan atau target tanpa variasi.")
            lines = [dict(device=d,split=split,origin_utc=w["origin_ts"].isoformat(),
                          target_utc=w["target_ts"].isoformat(),actual_ppm=w["y"],
                          persistence_ppm=w["persistence"]) for w in rows]
            group = []
            for seed in SEEDS:
                ck = torch.load(paths[d,seed], map_location="cpu", weights_only=True)
                require(ck["seed"]==seed and ck["device_id"]==d and ck["config"]==CONFIG[d],
                        "Checkpoint tidak cocok.")
                forecast = predict(ck, rows, scaler, "cuda")
                s = metrics(y, forecast)
                require(all(math.isfinite(s[k]) for k in KEYS), "Metrik tidak terhingga.")
                for line, value in zip(lines,forecast):
                    line[f"gru_{seed}_ppm"] = value
                gain = 100*(1-s["RMSE_ppm"]/e0["RMSE_ppm"])
                group.append(s)
                scores.append(dict(device=d,split=split,seed=seed,epochs=len(ck["history"]),
                                   **s,gain_pct=gain))
            preds.extend(lines)
            result = dict(device=d,split=split,n=len(y),seeds=len(SEEDS))
            for k in KEYS:
                values = [s[k] for s in group]
                result["persistence_"+k] = e0[k]
                result["mean_"+k] = stats.mean(values)
                result["sd_"+k] = stats.stdev(values)
            result["gain_pct"] = 100*(1-result["mean_RMSE_ppm"]/e0["RMSE_ppm"])
            result["wins"] = sum(s["RMSE_ppm"] < e0["RMSE_ppm"] for s in group)
            summary.append(result)
            print(f"{d} {split} | E0 {e0['RMSE_ppm']:.3f} | GRU {result['mean_RMSE_ppm']:.3f} ± {result['sd_RMSE_ppm']:.3f} ppm | gain {result['gain_pct']:+.2f}% | unggul {result['wins']}/5")
    table(OUT/"per_seed.csv", scores)
    table(OUT/"predictions.csv", preds)
    table(OUT/"summary.csv", summary)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Periksa input tanpa melatih model")
    mode.add_argument("--run", action="store_true", help="Latih atau lanjutkan, lalu evaluasi")
    args = parser.parse_args()
    data, manifest = prepare()
    import torch
    require(torch.cuda.is_available(), "CUDA belum aktif. Jalankan source ~/activate-gru-gpu.sh.")
    torch.set_num_threads(2)
    manifest.update(torch_version=str(torch.__version__), gpu=torch.cuda.get_device_name(0))
    print("GPU:",manifest["gpu"])
    if args.check:
        print("INPUT ML-13 SESUAI")
        return
    OUT.mkdir(exist_ok=True)
    with (OUT/".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("ML-13 masih berjalan di sesi lain.")
        path = OUT/"manifest.json"
        if path.exists():
            require(read(path) == manifest, "Input, kode atau environment berubah. Jangan campurkan hasil.")
        else:
            write(path, manifest)
        paths = fit(data, torch)
        evaluate(data, paths, torch)
        print("ML-13 SELESAI |", OUT)

if __name__ == "__main__":
    main()
