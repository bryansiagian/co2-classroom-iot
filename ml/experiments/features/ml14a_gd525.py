#!/usr/bin/env python3
"""ML-14A GD 525 | Pengaruh tambahan PIR pada konfigurasi tetap ML-13.
Jalankan dengan --check lalu --run di lingkungan GPU H200. Semua keluaran
ditulis di ~/gd525-experiments/ml14a_pir_20261204. Tidak menulis ke repo.
"""
import argparse
import csv
import fcntl
import hashlib
import json
import math
from pathlib import Path
import statistics as stats
import sys
sys.dont_write_bytecode = True

HOME = Path.home()
REPO = Path(__file__).resolve().parents[3]
ROOT = HOME / "gd525-experiments"
AUDIT = ROOT / "audit_20261204"
ML11 = ROOT / "ml11_lookback_20261204"
ML13 = ROOT / "ml13_five_seeds_20261204"
OUT = ROOT / "ml14a_pir_20261204"
sys.path.insert(0, str(REPO / "ml/pipeline"))
from train import MinMax, load_rows, metrics, parse_time, predict, train_one, windows

SEEDS = [42, 43, 44, 45, 46]
LOOKBACK = HORIZON = 15
CO, PIR = "co2_only", "co2_pir"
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

def records(path):
    with path.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))

def make_rows(co, p):
    # PIR per menit dari ML-10. Abaikan syarat kelengkapan suhu dan RH.
    multi = records(p)
    require(len(multi) == len(co), "Jumlah menit berbeda")
    joined, filled, active, missing = [], 0, 0, 0
    last, split, age = None, None, 0
    for x, r in zip(co,multi):
        require(parse_time(r["minute_utc"]) == x["ts"] and r["split"] == x["split"],
                f"Timestamp/split berbeda pada {p}")
        if split != x["split"]:
            last, split, age = None, x["split"], 0
        require((r["target_observed"]=="1") == x["target_observed"], "Label CO2 berbeda")
        if x["target_observed"]:
            require(float(r["co2_ppm"]) == x["x"][0], "Agregat CO2 berbeda")
        v = float(r["pir"]) if r["pir"] else math.nan
        if r["filled_pir"]=="1":
            age += 1
            require(last is not None and age <= 5 and last == v and int(r["n_pir"]) < 5,
                    f"Pengisian PIR tidak valid pada {x['ts']}")
            filled += 1
        elif math.isfinite(v):
            require(v in (0,1) and int(r["n_pir"])>=5, f"PIR tidak valid pada {x['ts']}")
            last, age = v, 0
            active += int(v)
        else:
            age += 1
            missing += 1
        joined.append({**x, "x":(x["x"][0],v),
                       "features_valid":x["features_valid"] and v in (0,1)})
    return joined, dict(minutes=len(co),pir_active_observed=active,pir_filled=filled,pir_missing=missing)

def prepare():
    prev = read(ML13/"manifest.json")
    require(prev["config"]==CONFIG and prev["seeds"]==SEEDS and prev["profile"]==CO
            and prev["lookback"]==prev["horizon"]==15 and prev["epochs"]==100
            and prev["patience"]==10, "Konfigurasi ML-13 berbeda.")
    files = [ML13/"manifest.json",ML13/"predictions.csv",ML13/"per_seed.csv",Path(__file__)]
    def verified(p):
        require(prev["sha256"].get(str(p))==digest(p), f"File berubah sejak ML-13: {p}")
        files.append(p)
        return p
    verified(REPO/"ml/pipeline/train.py")
    base = {s:targets(verified(ML11/f"shared_{s}_targets.csv"),n) for s,n in [("val",NVAL),("test",NTEST)]}
    require(base["val"][-1]<base["test"][0], "Periode tidak berurutan")
    saved, score13 = {}, {}
    for r in records(ML13/"predictions.csv"):
        k = (r["device"],r["split"],parse_time(r["target_utc"]))
        require(k not in saved,"Target ganda di ML-13")
        saved[k]=r
    for r in records(ML13/"per_seed.csv"):
        score13[r["device"],r["split"],int(r["seed"])]=r
    shared = {s:set(v) for s,v in base.items()}
    info, data = {}, {}
    ref=None
    for d in CONFIG:
        folder = AUDIT/"lookback_15"/d
        co=load_rows(verified(folder/CO/"minutes.csv"),CO)
        grid=[(r["ts"],r["split"]) for r in co]
        require(ref is None or grid == ref, "Grid dua perangkat berbeda")
        ref=grid
        p=folder/"multivariate/minutes.csv"
        files.append(p)
        joined, info[d]=make_rows(co,p)
        both={CO:windows(co,15,15),PIR:windows(joined,15,15)}
        maps={k:{s:{w["target_ts"]:w for w in g} for s,g in v.items()} for k,v in both.items()}
        for s,ts in base.items():
            shared[s].intersection_update(maps[PIR][s])
            y, old = [], {seed:[] for seed in SEEDS}
            for t in ts:
                w=maps[CO][s][t]
                r=saved[d,s,t]
                require(parse_time(r["origin_utc"])==w["origin_ts"] and
                        float(r["actual_ppm"])==w["y"] and float(r["persistence_ppm"])==w["persistence"],
                        f"Prediksi ML-13 tidak cocok: {d} {t}")
                y.append(w["y"])
                for seed in SEEDS:
                    old[seed].append(float(r[f"gru_{seed}_ppm"]))
            for seed in SEEDS:
                m=metrics(y,old[seed])
                require(all(math.isclose(m[k],float(score13[d,s,seed][k]),abs_tol=1e-7) for k in KEYS),
                        f"Metrik ML-13 berbeda: {d} {s} {seed}")
        # MinMax CO2 yang sama, PIR biner dipertahankan 0 atau 1.
        sc=MinMax.fit([r for r in co if r["split"]=="train"],CO)
        sc2=MinMax(("co2_ppm","pir"),sc.minimum+[0.0],sc.scale+[1.0])
        data[d]=(maps,{CO:sc,PIR:sc2})
    times={s:sorted(v) for s,v in shared.items()}
    for s in times:
        require(len(times[s])>=30,f"Terlalu sedikit target {s}")
        print(f"{s}: {len(times[s])}/{len(base[s])} target bersama, {len(base[s])-len(times[s])} dikeluarkan")
    for d,(maps,scalers) in data.items():
        train=sorted(maps[PIR]["train"])
        require(len(train)>=30 and set(train)<=maps[CO]["train"].keys(),"Jendela latih tidak sesuai")
        reuse=(len(train)==len(maps[CO]["train"]) and times["val"]==base["val"])
        info[d].update(train=len(train),train_co2_original=len(maps[CO]["train"]),reuse_ml13=reuse)
        selected={"train":train,**times}
        groups={k:{s:[maps[k][s][t] for t in ts] for s,ts in selected.items()} for k in [CO,PIR]}
        data[d]=groups,scalers
        print(d,info[d])
    return data, saved, dict(config=CONFIG,seeds=SEEDS,lookback=15,horizon=15,epochs=100,patience=10,
        audit=info,counts={s:len(v) for s,v in times.items()},sha256={str(f):digest(f) for f in files})

def fit(data,meta,torch):
    jobs=[(d,k,seed) for d in CONFIG for k in (CO,PIR)
          if k==PIR or not meta["audit"][d]["reuse_ml13"] for seed in SEEDS]
    paths={}
    for i,(d,k,seed) in enumerate(jobs,1):
        g,scalers=data[d]
        c=CONFIG[d]
        folder=OUT/d/k/f"seed_{seed}"
        folder.mkdir(parents=True,exist_ok=True)
        ck,done=folder/"checkpoint.pt",folder/"done.json"
        paths[d,k,seed]=ck
        label=f"[{i:02d}/{len(jobs)}] {d} {k} seed {seed}"
        if done.exists() and ck.exists() and read(done)["sha256"]==digest(ck):
            print(label, "sudah lengkap")
            continue
        state=train_one(g[k]["train"],g[k]["val"],scalers[k],hidden=c["hidden"],layers=c["layers"],
                        epochs=100,patience=10,batch=c["batch"],learning_rate=c["lr"],seed=seed,device="cuda")
        require(math.isfinite(state["val_RMSE_ppm"]),"RMSE tidak valid")
        state["state_dict"]={name:t.detach().cpu() for name,t in state["state_dict"].items()}
        state.update(seed=seed,device_id=d,profile=k,scaler=scalers[k].as_dict(),config=c,lookback=15,horizon=15)
        tmp=ck.with_suffix(".pt.tmp")
        torch.save(state,tmp)
        tmp.replace(ck)
        write(folder/"history.json",state["history"])
        write(done,dict(sha256=digest(ck),epochs=len(state["history"]),val_RMSE_ppm=state["val_RMSE_ppm"]))
        print(label,f"RMSE val {state['val_RMSE_ppm']:.4f} ppm")
        del state
        torch.cuda.empty_cache()
    return paths

def evaluate(data,saved,paths,torch):
    per,summary,lines=[],[],[]
    for d,(g,scalers) in data.items():
        for s in ["val","test"]:
            rows=g[CO][s]
            y=[w["y"] for w in rows]
            e0=metrics(y,[w["persistence"] for w in rows])
            require(e0["R2"] is not None and e0["RMSE_ppm"]>0,"Baseline atau target konstan")
            local=[dict(device=d,split=s,origin_utc=w["origin_ts"].isoformat(),target_utc=w["target_ts"].isoformat(),
                        actual_ppm=w["y"],persistence_ppm=w["persistence"]) for w in rows]
            group=[]
            for seed in SEEDS:
                item=dict(device=d,split=s,seed=seed,n=len(y))
                for k in (CO,PIR):
                    if (d,k,seed) in paths:
                        state=torch.load(paths[d,k,seed],map_location="cpu",weights_only=True)
                        require((state["device_id"],state["profile"],state["seed"])==(d,k,seed),"Checkpoint berbeda")
                        z=predict(state,g[k][s],scalers[k],"cuda")
                    else:
                        require(k==CO,"Checkpoint PIR tidak ada")
                        z=[float(saved[d,s,w["target_ts"]][f"gru_{seed}_ppm"]) for w in rows]
                    for line,v in zip(local,z):
                        line[f"{k}_{seed}"]=v
                    m=metrics(y,z)
                    require(all(math.isfinite(m[name]) for name in KEYS),"Hasil tidak valid")
                    item.update({f"{k}_{name}":m[name] for name in KEYS})
                item["delta_rmse_ppm"]=item["co2_only_RMSE_ppm"]-item["co2_pir_RMSE_ppm"]
                per.append(item)
                group.append(item)
            lines.extend(local)
            r=dict(device=d,split=s,n=len(rows),seeds=len(SEEDS),co2_source="ML13" if (d,CO,42) not in paths else "refit")
            for name in KEYS:
                r[f"persistence_{name}"]=e0[name]
                for k in (CO,PIR):
                    values=[i[f"{k}_{name}"] for i in group]
                    r[f"{k}_{name}_mean"]=stats.mean(values)
                    r[f"{k}_{name}_sd"]=stats.stdev(values)
            a,b=r["co2_only_RMSE_ppm_mean"],r["co2_pir_RMSE_ppm_mean"]
            r["gain_vs_co2_pct"]=100*(1-b/a) if a else None
            r["gain_vs_persistence_pct"]=100*(1-b/e0["RMSE_ppm"])
            r["pir_wins_vs_co2"]=sum(i["delta_rmse_ppm"]>0 for i in group)
            r["delta_rmse_ppm_sd"]=stats.stdev(i["delta_rmse_ppm"] for i in group)
            summary.append(r)
            gain=f"{r['gain_vs_co2_pct']:+.2f}%" if a else "N/A"
            print(f"{d} {s} n={len(y)} | RMSE (ppm) E0 {e0['RMSE_ppm']:.3f} | CO2 {a:.3f} | CO2+PIR {b:.3f} | gain vs CO2 {gain} | {r['pir_wins_vs_co2']}/5")
    table(OUT/"per_seed.csv",per)
    table(OUT/"predictions.csv",lines)
    table(OUT/"summary.csv",summary)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Periksa input tanpa melatih model")
    mode.add_argument("--run", action="store_true", help="Latih atau lanjutkan, lalu evaluasi")
    args = parser.parse_args()
    data, saved, manifest = prepare()
    import torch
    require(torch.cuda.is_available(), "CUDA belum aktif. Jalankan source ~/activate-gru-gpu.sh.")
    torch.set_num_threads(2)
    manifest.update(torch_version=str(torch.__version__), gpu=torch.cuda.get_device_name(0))
    print("GPU:",manifest["gpu"])
    if args.check:
        print("INPUT ML-14A SESUAI")
        return
    OUT.mkdir(exist_ok=True)
    with (OUT/".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("ML-14A masih berjalan di sesi lain.")
        path = OUT/"manifest.json"
        if path.exists():
            require(read(path) == manifest, "Input, kode atau environment berubah. Jangan campurkan hasil.")
        else:
            write(path, manifest)
        paths = fit(data, manifest, torch)
        evaluate(data, saved, paths, torch)
        print("ML-14A SELESAI |", OUT)

if __name__ == "__main__":
    main()
