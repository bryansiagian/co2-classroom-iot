#!/usr/bin/env python3
"""ML-14B untuk kedua ESP32 dengan lima seed dan timestamp identik.
same memakai estimasi suhu/RH yang tersimpan persis pada jam yang sama.
Hanya analisis retrospektif karena informasi masa depan dapat masuk.
previous menggeser rata-rata satu jam ke jam berikutnya untuk simulasi
dengan informasi yang sudah tersedia. Keduanya tetap memakai proksi ESP32-2.
Baca snapshot SQLite saja. Tidak menulis ke repo atau model aktif.
"""
from contextlib import closing
from datetime import timedelta, timezone
import sqlite3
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
ML14A = ROOT / "ml14a_pir_20261204"
DB = REPO/"backups/co2class_20261204_040222.db"
RUN = "20261203_234613_545551"
EXPECTED = 52142
A, B = "esp32_gd525", "esp32_gd525_02"
HOUR, MINUTE = timedelta(hours=1), timedelta(minutes=1)
WIB = timezone(timedelta(hours=7))
sys.path.insert(0, str(REPO / "ml/pipeline"))
from train import MinMax, load_rows, metrics, parse_time, predict, train_one, windows

SEEDS = [42, 43, 44, 45, 46]
LOOKBACK = HORIZON = 15
CO, PIR = "co2_only", "co2_pir"
CONFIG = {
    "esp32_gd525": dict(config_id=4, hidden=32, layers=1, batch=32, lr=0.001, dropout=0.0),
    "esp32_gd525_02": dict(config_id=2, hidden=16, layers=1, batch=64, lr=0.0005, dropout=0.0)
}
START = parse_time("2026-11-27T20:23:00+07:00")
STOP = parse_time("2026-12-03T23:00:00+07:00")
MULTI = "multivariate"
PROFILES = (CO, PIR, MULTI)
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

def records(p):
    with p.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))

def imputed_hours():
    """Read the recorded estimates from an unmodified backup, never from the live service."""
    require(DB.is_file(), f"Snapshot tidak ditemukan: {DB}")
    hours, samples, per_min = {}, {}, {}
    n = 0
    h = hashlib.sha256()
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        sql = """
            SELECT l.reading_id,l.received_at,l.hour_wib,l.new_temp,l.new_rh,l.n_temp,l.n_rh
            FROM gd525_dht_imputation_log AS l
            JOIN sensor_reading AS s ON s.id=l.reading_id AND s.received_at=l.received_at
            WHERE l.run_id=? AND l.undone_at IS NULL AND l.source_device=?
              AND s.room_id='gd525' AND s.device_id=?
              AND l.old_temp IS NULL AND l.old_rh IS NULL
              AND s.temp_in_c=l.new_temp AND s.hum_in_pct=l.new_rh
              AND instr(s.quality_flags,'temp_d2_hour_imputed')>0
              AND instr(s.quality_flags,'rh_d2_hour_imputed')>0
            ORDER BY l.reading_id
        """
        for row in con.execute(sql,(RUN,B,A)):
            rid, stamp, label, temp, rh, nt, nr = row
            m = parse_time(stamp).replace(second=0, microsecond=0)
            hour = m.replace(minute=0)
            require(hour.astimezone(WIB).strftime("%Y-%m-%d %H:00")==label,
                    f"Jam imputasi tidak cocok, id {rid}")
            require(START<=m<STOP and -10<=temp<=60 and 0<=rh<=100 and nt>0 and nr>0,
                    f"Imputasi tidak valid, id {rid}")
            val = (float(temp),float(rh))
            require(hours.setdefault(hour,val)==val, f"Nilai berbeda dalam satu jam {label}")
            samples[hour]=(nt,nr)
            per_min[m]=per_min.get(m,0)+1
            n+=1
            h.update((json.dumps(row)+"\n").encode())
    require(n==EXPECTED, f"Log yang sesuai {n} dari {EXPECTED}. Periksa snapshot dan ID imputasi.")
    print(f"ESP32-1 | {n:,} paket suhu dan RH terimputasi, {len(hours)} jam sumber")
    return hours,samples,per_min,h.hexdigest()

def prepare(timing):
    prev=read(ML14A/"manifest.json")
    require(prev["config"]==CONFIG and prev["seeds"]==SEEDS and
            prev["lookback"]==prev["horizon"]==15 and prev["epochs"]==100 and prev["patience"]==10,
            "Konfigurasi ML-14A berbeda")
    hours,samples,per_min,checksum=imputed_hours()
    files=[ML14A/"manifest.json",ML14A/"predictions.csv",Path(__file__).resolve()]
    def verified(p):
        require(p.is_file() and prev["sha256"].get(str(p))==digest(p),f"Input berbeda dari ML-14A: {p}")
        files.append(p)
        return p
    verified(REPO/"ml/pipeline/train.py")
    ref={d:{"val":{}, "test":{}} for d in CONFIG}
    for r in records(ML14A/"predictions.csv"):
        t=parse_time(r["target_utc"])
        rr=ref[r["device"]][r["split"]]
        require(t not in rr, "Duplikasi target ML-14A")
        rr[t]=r
    for s in ("val","test"):
        require(len(ref[A][s])==prev["counts"][s] and ref[A][s].keys()==ref[B][s].keys(),
                f"Target ML-14A {s} berbeda")
    grid=None
    maps={}
    audit=[]
    for d in CONFIG:
        folder=AUDIT/"lookback_15"/d
        co=load_rows(verified(folder/CO/"minutes.csv"),CO)
        multi=load_rows(verified(folder/MULTI/"minutes.csv"),MULTI)
        g=[(r["ts"],r["split"]) for r in co]
        require(g==[(r["ts"],r["split"]) for r in multi] and (grid is None or grid==g),
                "Grid menit tidak sama")
        grid=g
        bounds={s:(min(t for t,k in g if k==s),max(t for t,k in g if k==s)+MINUTE)
                for s in ("train","val","test")}
        require(bounds["train"][1]==bounds["val"][0] and bounds["val"][1]==bounds["test"][0],
                "Split tidak kronologis")
        rows={CO:co,PIR:[],MULTI:[]}
        last=None
        for x,m in zip(co,multi):
            t,s=x["ts"],x["split"]
            c=x["x"][0]
            require(x["target_observed"]==m["target_observed"] and
                    (not x["features_valid"] or c==m["x"][0]),f"Grid CO2 berbeda pada {t}")
            _,temp,rh,pir=m["x"]
            require(not math.isfinite(pir) or pir in (0,1), "PIR bukan biner")
            ok=x["features_valid"] and pir in (0,1)
            rows[PIR].append({**x,"x":(c,pir),"features_valid":ok})
            if d==A:
                src=t.replace(minute=0)-(HOUR if timing=="previous" else timedelta())
                # Never use an hourly mean derived from a later split.
                safe=src in hours and src+HOUR<=bounds[s][1]
                if timing=="same":
                    safe=safe and per_min.get(t,0)>=5
                else:
                    safe=safe and src+HOUR<=t
                if safe:
                    temp,rh=hours[src]
                    last=(t,s,src)
                    method="logged_hour" if timing=="same" else "previous_hour"
                elif (timing=="same" and last and last[1:]==(s,src) and
                      t-last[0]<=5*MINUTE and t<STOP):
                    temp,rh=hours[src]
                    method="forward_fill_max5"
                else:
                    temp=rh=math.nan
                    method="excluded"
                audit.append(dict(minute_utc=t.isoformat(),split=s,method=method,
                    source_hour_wib=src.astimezone(WIB).isoformat() if math.isfinite(temp) else "",
                    imputed_packets=per_min.get(t,0),temp_in_c=temp if math.isfinite(temp) else "",
                    hum_in_pct=rh if math.isfinite(rh) else ""))
            valid=ok and math.isfinite(temp) and math.isfinite(rh) and (d==A or m["features_valid"])
            rows[MULTI].append({**x,"x":(c,temp,rh,pir),"features_valid":valid})
        maps[d]={k:{s:{w["target_ts"]:w for w in items} for s,items in windows(rows[k],15,15).items()}
                 for k in PROFILES}
    groups={d:{k:{} for k in PROFILES} for d in CONFIG}
    counts={}
    for s in ("train","val","test"):
        common=set.intersection(*(set(maps[d][k][s]) for d in CONFIG for k in PROFILES))
        if s!="train":
            common.intersection_update(ref[A][s])
        ts=sorted(common)
        require(len(ts)>=30,f"Jumlah jendela bersama {s} hanya {len(ts)}")
        counts[s]=len(ts)
        initial=len(ref[A][s]) if s!="train" else len(set(maps[A][CO][s])&set(maps[B][CO][s]))
        print(f"{s:5} | {len(ts)}/{initial} target bersama | WIB {ts[0].astimezone(WIB):%d/%m %H:%M} hingga {ts[-1].astimezone(WIB):%d/%m %H:%M}")
        for d in CONFIG:
            for k in PROFILES:
                groups[d][k][s]=[maps[d][k][s][t] for t in ts]
            for t in ts:
                w=maps[d][CO][s][t]
                require(t-w["origin_ts"]==15*MINUTE,"Horizon salah")
                for k in (PIR,MULTI):
                    other=maps[d][k][s][t]
                    require(all(w[f]==other[f] for f in ("y","origin_ts","persistence")),"Label berbeda")
                if s!="train":
                    old=ref[d][s][t]
                    require(w["origin_ts"]==parse_time(old["origin_utc"]) and w["y"]==float(old["actual_ppm"])
                            and w["persistence"]==float(old["persistence_ppm"]), "Target berbeda dari ML-14A")
    data={}
    for d in CONFIG:
        # Fit on the exact input minutes of the retained training windows.
        g=groups[d]
        sm=MinMax.fit([dict(x=x,features_valid=True) for w in g[MULTI]["train"] for x in w["X"]],MULTI)
        sm.minimum[3],sm.scale[3]=0.,1.
        sc=MinMax(("co2_ppm",),sm.minimum[:1],sm.scale[:1])
        sp=MinMax(("co2_ppm","pir"),sc.minimum+[0.],sc.scale+[1.])
        data[d]=(g,{CO:sc,PIR:sp,MULTI:sm})
    print("Mode:",timing,"| ESP32-1: suhu/RH dari ESP32-2 | ESP32-2: audit ML-10")
    if timing=="same":
        print("RETROSPEKTIF: rata-rata satu jam dapat mencakup waktu setelah prediksi. Jangan gunakan untuk deployment.")
    return data,dict(config=CONFIG,seeds=SEEDS,counts=counts,lookback=15,horizon=15,
        epochs=100,patience=10,timing=timing,retrospective=timing=="same",snapshot=str(DB),
        imputation_run=RUN,imputed_rows=EXPECTED,imputation_sha256=checksum,
        source={A:"imputed_from_device_2_"+timing+"_hour",B:"ML10_DHT22_with_short_forward_fill"},
        sha256={str(f):digest(f) for f in files}),audit

def fit(data,meta,torch):
    jobs=[(d,k,seed) for d in CONFIG for k in PROFILES for seed in SEEDS]
    paths={}
    for i,(d,k,seed) in enumerate(jobs,1):
        g,scalers=data[d]
        c=CONFIG[d]
        folder=OUT/d/k/f"seed_{seed}"
        folder.mkdir(parents=True,exist_ok=True)
        ck,done=folder/"checkpoint.pt",folder/"done.json"
        paths[d,k,seed]=ck
        label=f"[{i:02d}/{len(jobs)}] {d} {k} seed {seed}"
        if done.exists() and ck.exists() and read(done)["sha256"]==digest(ck) and read(done).get("manifest")==digest(OUT/"manifest.json"):
            print(label, "sudah lengkap")
            continue
        state=train_one(g[k]["train"],g[k]["val"],scalers[k],hidden=c["hidden"],layers=c["layers"],
                        epochs=100,patience=10,batch=c["batch"],learning_rate=c["lr"],seed=seed,device="cuda")
        require(math.isfinite(state["val_RMSE_ppm"]),"RMSE tidak valid")
        state["state_dict"]={name:t.detach().cpu() for name,t in state["state_dict"].items()}
        state.update(timing=meta["timing"],dht_source=meta["source"][d] if k==MULTI else "unused",exploratory_only=True,seed=seed,device_id=d,profile=k,scaler=scalers[k].as_dict(),config=c,lookback=15,horizon=15)
        tmp=ck.with_suffix(".pt.tmp")
        torch.save(state,tmp)
        tmp.replace(ck)
        write(folder/"history.json",state["history"])
        write(done,dict(manifest=digest(OUT/"manifest.json"),sha256=digest(ck),epochs=len(state["history"]),val_RMSE_ppm=state["val_RMSE_ppm"]))
        print(label,f"RMSE val {state['val_RMSE_ppm']:.4f} ppm")
        del state
        torch.cuda.empty_cache()
    return paths

def evaluate(data,paths,torch):
    per,summary,lines=[],[],[]
    for d,(g,scalers) in data.items():
        for s in ["val","test"]:
            rows=g[CO][s]
            y=[w["y"] for w in rows]
            e0=metrics(y,[w["persistence"] for w in rows])
            require(e0["R2"] is not None and e0["RMSE_ppm"]>0,"Baseline atau target konstan")
            local=[dict(device=d,split=s,dht_scenario=TIMING,origin_utc=w["origin_ts"].isoformat(),target_utc=w["target_ts"].isoformat(),
                        actual_ppm=w["y"],persistence_ppm=w["persistence"]) for w in rows]
            group=[]
            for seed in SEEDS:
                item=dict(device=d,split=s,dht_scenario=TIMING,seed=seed,n=len(y))
                for k in PROFILES:
                    state=torch.load(paths[d,k,seed],map_location="cpu",weights_only=True)
                    require((state["device_id"],state["profile"],state["seed"])==(d,k,seed),"Checkpoint berbeda")
                    z=predict(state,g[k][s],scalers[k],"cuda")
                    for line,v in zip(local,z):
                        line[f"{k}_{seed}"]=v
                    m=metrics(y,z)
                    require(all(math.isfinite(m[name]) for name in KEYS),"Hasil tidak valid")
                    item.update({f"{k}_{name}":m[name] for name in KEYS})
                for comp in (CO,PIR):
                    item["delta_vs_"+comp]=item[comp+"_RMSE_ppm"]-item["multivariate_RMSE_ppm"]
                per.append(item)
                group.append(item)
            lines.extend(local)
            r=dict(device=d,split=s,dht_scenario=TIMING,n=len(rows),seeds=len(SEEDS),co2_source="refit")
            for name in KEYS:
                r[f"persistence_{name}"]=e0[name]
                for k in PROFILES:
                    values=[i[f"{k}_{name}"] for i in group]
                    r[f"{k}_{name}_mean"]=stats.mean(values)
                    r[f"{k}_{name}_sd"]=stats.stdev(values)
            print(f"\n{s.upper()} | {d} | n={len(y)} | rerata +/- SD lima seed")
            print("Model              MAE (ppm)           RMSE (ppm)          R2")
            print("Persistence       ", "  ".join(f"{e0[k]:<18.4f}" for k in KEYS))
            for k in PROFILES:
                cells=[f"{r[k+'_'+name+'_mean']:.4f} +/- {r[k+'_'+name+'_sd']:.4f}" for name in KEYS]
                print(f"{k:<18}"+ "  ".join(f"{v:<18}" for v in cells))
            b=r["multivariate_RMSE_ppm_mean"]
            for comp in (CO,PIR,"persistence"):
                a=e0["RMSE_ppm"] if comp=="persistence" else r[comp+"_RMSE_ppm_mean"]
                require(a>0,"RMSE pembanding nol")
                gain=100*(1-b/a)
                wins=sum(i["multivariate_RMSE_ppm"] < (i[comp+"_RMSE_ppm"] if comp!="persistence" else a)
                         for i in group)
                r["gain_vs_"+comp+"_pct"]=gain
                r["wins_vs_"+comp]=wins
                print(f"Penurunan RMSE multivariat vs {comp}: {gain:+.3f}% | unggul {wins}/5 seed")
            summary.append(r)
    table(OUT/"per_seed.csv",per)
    table(OUT/"predictions.csv",lines)
    table(OUT/"summary.csv",summary)

def main():
    global OUT, TIMING
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Periksa input tanpa melatih model")
    mode.add_argument("--run", action="store_true", help="Latih atau lanjutkan, lalu evaluasi")
    parser.add_argument("--timing",choices=("same","previous"),default="same",
                        help="same = imputasi yang tersimpan, previous = jam sebelumnya")
    args = parser.parse_args()
    TIMING=args.timing
    OUT=ROOT/f"ml14b_pair_{TIMING}_20261204"
    data, manifest, audit = prepare(TIMING)
    import torch
    require(torch.cuda.is_available(), "CUDA belum aktif. Jalankan source ~/activate-gru-gpu.sh.")
    torch.set_num_threads(2)
    manifest.update(torch_version=str(torch.__version__), gpu=torch.cuda.get_device_name(0))
    print("GPU:",manifest["gpu"])
    if args.check:
        print("INPUT ML-14B KEDUA ESP32 SESUAI")
        return
    OUT.mkdir(exist_ok=True)
    with (OUT/".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("ML-14B masih berjalan di sesi lain.")
        path = OUT/"manifest.json"
        if path.exists():
            require(read(path) == manifest, "Input, kode atau environment berubah. Jangan campurkan hasil.")
        else:
            write(path, manifest)
        table(OUT/"esp32_1_dht_audit.csv",audit)
        paths = fit(data, manifest, torch)
        evaluate(data, paths, torch)
        print("ML-14B SELESAI |", OUT)

if __name__ == "__main__":
    main()
