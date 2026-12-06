#!/usr/bin/env python3
"""GD 525 ML-14C/D/E. CO2 only, t+15. Offline evaluation on both devices."""
import sys
sys.dont_write_bytecode=True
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
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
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

OLD=OUT
OUT=ROOT/"ml14cde_transfer_20261204"
A,B=CONFIG
FT=dict(hidden=32,layers=1,batch=32,epochs=15,patience=5,learning_rate=.0002)
POOL=dict(hidden=32,layers=1,batch=32,epochs=100,patience=10,learning_rate=.001)

def load(p):
    return torch.load(p,map_location="cpu",weights_only=True)

def verify(data,meta):
    prev=read(OLD/"manifest.json")
    for key in meta:
        if key!="script_sha256":
            require(prev[key]==meta[key],f"ML-13 berbeda: {key}")
    meta.update(source_manifest=digest(OLD/"manifest.json"),fine_tune=FT,pooled=POOL,device_ids={A:0,B:1})
    sources={}
    for d in CONFIG:
        for seed in SEEDS:
            folder=OLD/d/f"seed_{seed}"
            p=folder/"checkpoint.pt"
            h=digest(p)
            require(h==read(folder/"done.json")["sha256"],f"Checkpoint rusak: {p}")
            ck=load(p)
            require(ck["seed"]==seed and ck["device_id"]==d and ck["config"]==CONFIG[d]
                    and ck["scaler"]==data[d][1].as_dict() and ck["profile"]==PROFILE and
                    ck["lookback"]==ck["horizon"]==15, f"Metadata berbeda: {p}")
            meta["sha256"][str(p)]=h
            sources[d,seed]=ck
        g=data[d][0]
        require(max(w["target_ts"] for w in g["train"])<g["val"][0]["origin_ts"]
                and g["val"][-1]["target_ts"]<g["test"][0]["origin_ts"],"Urutan waktu salah")
    print("10 checkpoint ML-13 dan scaler sesuai")
    return sources

def experiment(data,sources):
    a,sa=data[A]
    b,sb=data[B]
    pooled={}
    for j,d in enumerate(CONFIG):
        pooled[d]={s:[dict(w,X=tuple((x[0],float(j)) for x in w["X"])) for w in rows]
                   for s,rows in data[d][0].items()}
    joint={s:pooled[A][s]+pooled[B][s] for s in ("train","val")}
    values=[x[0] for w in joint["train"] for x in w["X"]]
    sp=MinMax(("co2_ppm","device_id"),[min(values),0.],[max(values)-min(values) or 1.,1.])
    signature=digest(OUT/"manifest.json")
    def fit(name,seed,groups,scale,cfg,initial=None):
        folder=OUT/name/f"seed_{seed}"
        folder.mkdir(parents=True,exist_ok=True)
        ck=folder/"checkpoint.pt"
        done=folder/"done.json"
        if done.exists() and ck.exists() and read(done)==dict(signature=signature,sha256=digest(ck)):
            print(name,seed,"sudah lengkap")
            return load(ck)
        state=train_one(groups["train"],groups["val"],scale,seed=seed,device="cuda",
                        initial_state=initial,**cfg)
        require(math.isfinite(state["val_RMSE_ppm"]),"Validasi gagal")
        state["state_dict"]={k:t.detach().cpu() for k,t in state["state_dict"].items()}
        state.update(seed=seed,model=name,config=cfg,scaler=scale.as_dict(),lookback=15,horizon=15,
                     device_ids={A:0,B:1} if name=="pooled" else {},target_device=B if name=="finetune" else "both")
        tmp=ck.with_suffix(".tmp")
        torch.save(state,tmp)
        tmp.replace(ck)
        write(done,dict(signature=signature,sha256=digest(ck)))
        print(name,seed,"epoch",len(state["history"]),"RMSE val",round(state["val_RMSE_ppm"],4))
        torch.cuda.empty_cache()
        return state
    models={}
    for seed in SEEDS:
        models["finetune",seed]=fit("finetune",seed,b,sa,FT,sources[A,seed]["state_dict"])
        models["pooled",seed]=fit("pooled",seed,joint,sp,POOL)
    summary,per,lines=[],[],[]
    for d,(g,sc) in data.items():
        for s in ("val","test"):
            rows=g[s]
            y=[w["y"] for w in rows]
            base=[w["persistence"] for w in rows]
            ref=metrics(y,base)
            block=[dict(device=d,split=s,origin_utc=w["origin_ts"].isoformat(),
                        target_utc=w["target_ts"].isoformat(),actual_ppm=w["y"],
                        persistence_ppm=w["persistence"]) for w in rows]
            print(f"\n{s.upper()} | {d} | n={len(y)}")
            print("Model        MAE       RMSE +/- SD        R2     Gain vs E0")
            own=[]
            for k in ["persistence","own"]+(["direct","finetune"] if d==B else [])+["pooled"]:
                scores=[]
                for seed in ([None] if k=="persistence" else SEEDS):
                    if k=="persistence":
                        m=ref
                    else:
                        if k=="own": ck,ws,scale=sources[d,seed],rows,sc
                        elif k=="direct": ck,ws,scale=sources[A,seed],rows,sa
                        elif k=="finetune": ck,ws,scale=models[k,seed],rows,sa
                        else: ck,ws,scale=models[k,seed],pooled[d][s],sp
                        z=predict(ck,ws,scale,"cuda")
                        m=metrics(y,z)
                        for r,v in zip(block,z): r[f"{k}_{seed}_ppm"]=v
                    require(all(math.isfinite(m[q]) for q in KEYS),"Metrik gagal")
                    scores.append(m)
                    per.append(dict(device=d,split=s,model=k,seed=seed,**m))
                r=dict(device=d,split=s,model=k,n=len(y),runs=len(scores))
                for q in KEYS:
                    vals=[m[q] for m in scores]
                    r[q]=stats.mean(vals)
                    r[q+"_sd"]=stats.stdev(vals) if len(vals)>1 else None
                if k=="own": own=[m["RMSE_ppm"] for m in scores]
                r["gain_pct"]=100*(1-r["RMSE_ppm"]/ref["RMSE_ppm"])
                r["wins_vs_own"]=sum(m["RMSE_ppm"]<v for m,v in zip(scores,own)) if k not in ("persistence","own") else None
                summary.append(r)
                sd="  --  " if k=="persistence" else f"{r['RMSE_ppm_sd']:.4f}"
                print(f"{k:12} {r['MAE_ppm']:7.3f}  {r['RMSE_ppm']:7.3f} +/- {sd}  {r['R2']:.4f}  {r['gain_pct']:+.2f}%")
            lines.extend(block)
    for name,items in [("summary",summary),("per_seed",per),("predictions",lines)]:
        table(OUT/(name+".csv"),items)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Periksa input tanpa melatih model")
    mode.add_argument("--run", action="store_true", help="Latih atau lanjutkan, lalu evaluasi")
    args = parser.parse_args()
    data, manifest = prepare()
    global torch
    import torch
    sources=verify(data,manifest)
    require(torch.cuda.is_available(), "CUDA belum aktif. Jalankan source ~/activate-gru-gpu.sh.")
    torch.set_num_threads(2)
    manifest.update(torch_version=str(torch.__version__), gpu=torch.cuda.get_device_name(0))
    print("GPU:",manifest["gpu"])
    if args.check:
        print("INPUT ML-14CDE SESUAI")
        return
    OUT.mkdir(exist_ok=True)
    with (OUT/".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("ML-14CDE masih berjalan di sesi lain.")
        path = OUT/"manifest.json"
        if path.exists():
            require(read(path) == manifest, "Input, kode atau environment berubah. Jangan campurkan hasil.")
        else:
            write(path, manifest)
        experiment(data,sources)
        print("ML-14CDE SELESAI |", OUT)

if __name__ == "__main__":
    main()
