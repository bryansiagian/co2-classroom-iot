"""Offline GD525. Minute-level forecast of any upcrossing within 15 minutes.
Event lead = earliest positive warning in the preceding 15 minutes.
A warning can cover multiple crossings. Not an occupancy/ventilation label.
"""
import csv,math,statistics as st
from datetime import datetime,timedelta,timezone
from pathlib import Path
from itertools import product
import argparse
root=Path.home()/"gd525-experiments"
base=root/"ml15bc_relative_20261204"
pred=root/"ml14cde_transfer_20261204"/"predictions.csv"
devices=["esp32_gd525","esp32_gd525_02"]
def read(p):
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def save(p,rows):
    with p.open("x",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
def minute(x):
    t=datetime.fromisoformat(x.replace("Z","+00:00"))
    if not t.tzinfo or t.second or t.microsecond:raise ValueError(x)
    return int(t.timestamp()//60)
def wib(t):
    return datetime.fromtimestamp(t*60,timezone(timedelta(hours=7))).isoformat()
def num(x):
    if x=="":return None
    v=float(x)
    if not math.isfinite(v):raise ValueError(x)
    return v
def check(b,msg):
    if not b: raise ValueError(msg)
def prepare():
    P=read(pred)
    params={r["device"]:r for r in read(base/"relative_parameters.csv")}
    data={}
    for d in devices:
        raw=read(base/(d+"_features.csv"))
        q=params[d]
        lo,hi=map(float,(q["baseline_p10_ppm"],q["event_p75_ppm"]))
        check(hi>lo,"P75 <= P10")
        for split,n in [("val",1354),("test",1308)]:
            grid={}
            for r in raw:
                if r["split"]!=split:continue
                t=minute(r["minute_utc"])
                check(t not in grid and r["device"]==d and float(r["event_level_ppm"])==hi,"Grid salah")
                grid[t]=tuple(num(r[k]) for k in ("co2_ppm","slope_5m_ppm_min","pir_recent_5m"))
            c={t:v[0] for t,v in grid.items() if v[0]!=None}
            events={t for t in c if t-1 in c and c[t-1]<hi<=c[t]}
            origins={}
            valid={}
            for r in P:
                if (r["device"],r["split"])!=(d,split):continue
                t,u=minute(r["origin_utc"]),minute(r["target_utc"])
                check(t not in origins and u==t+15 and u in c and t in grid and
                      math.isclose(c[u],float(r["actual_ppm"])),"Target tidak sesuai")
                origins[t]=u
                now,slope,pir=grid[t]
                if None in (now,slope,pir) or any(i not in c for i in range(t,t+16)):continue
                check(pir in (0,1) and math.isclose(now,float(r["persistence_ppm"])),"Input tidak sesuai")
                forecasts=[num(r[f"own_{j}_ppm"]) for j in range(42,47)]
                check(None not in forecasts,"Prediksi kosong")
                valid[t]=(now,slope,pir,st.mean(forecasts),any(i in events for i in range(t+1,t+16)))
            check(len(origins)==n,"Jumlah prediksi salah")
            data[d,split]=(lo,hi,events,origins,valid)
    for split in ("val","test"):
        a,b=[data[d,split] for d in devices]
        check(a[3]==b[3],"Waktu prediksi berbeda")
        shared=sorted(a[4].keys() & b[4].keys())
        check(shared,"Tidak ada irisan")
        for d in devices:
            lo,hi,events,origins,valid=data[d,split]
            # Only issue warnings while the current measurement is below the event level.
            rows={t:valid[t] for t in shared if valid[t][0]<hi}
            eligible=sorted(e for e in events if all(t in rows for t in range(e-15,e)))
            print(d,split,"asal",len(origins),"lengkap bersama",len(shared),"di bawah P75",len(rows),
                  "crossing",len(events),"dengan 15 kesempatan penuh",len(eligible))
            data[d,split]=(lo,hi,rows,eligible,sorted(events),len(shared))
    return data

def score(dataset,fraction,smin,gru,pir):
    lo,hi,rows,eligible,events,n=dataset
    threshold=lo+fraction*(hi-lo)
    alarms={t for t,(v,s,p,g,y) in rows.items() if (g if gru else v)>=threshold and s>=smin and (not pir or p==1)}
    positives={t for t,r in rows.items() if r[-1]}
    tp=len(alarms&positives)
    fp=len(alarms)-tp
    fn=len(positives)-tp
    tn=len(rows)-tp-fp-fn
    def div(x,y):return x/y if y else None
    lead={e:max((k for k in range(1,16) if e-k in alarms),default=None) for e in eligible}
    hits=[v for v in lead.values() if v]
    return dict(fraction=fraction,min_slope=smin,warning_ppm=threshold,event_ppm=hi,shared=n,
                minutes=len(rows),tp=tp,fp=fp,fn=fn,tn=tn,precision=div(tp,tp+fp),
                recall=div(tp,tp+fn),F1=div(2*tp,2*tp+fp+fn) if positives else None,
                crossings=len(events),eligible=len(eligible),detected=len(hits),event_recall=div(len(hits),len(eligible)),
                median_lead_min=st.median(hits) if hits else None),lead,alarms
def fmt(v):return "NA" if v is None else f"{v:.3f}"
def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    for opt in ("--check","--run"):g.add_argument(opt,action="store_true")
    args=p.parse_args()
    data=prepare()
    if args.check:return
    results,details,grid,minutes=[],[],[],[]
    for d in devices:
        choices=[]
        for f,s in product([.5,.7,.85,.95],[.5,1,2,3,5,10]):
            r,_,_=score(data[d,"val"],f,s,False,False)
            grid.append(dict(device=d,**r))
            if r["F1"] is not None:choices.append((r["F1"],-r["fp"],f,s))
        check(choices and max(choices)[0]>0,"Validasi tidak menghasilkan aturan dengan F1 positif")
        _,_,f,s=max(choices)
        for split in ("val","test"):
            ds=data[d,split]
            print("\n",d,split,"fraksi",f,"slope minimum",s)
            print("Model             Precision Recall F1    FP(menit) Kejadian Lead median")
            for gru,pir in product([False,True],repeat=2):
                name=("GRU_mean5" if gru else "Persistence")+("+PIR" if pir else "")
                r,lead,alarms=score(ds,f,s,gru,pir)
                key=dict(device=d,split=split,model=name)
                results.append(dict(**key,**r))
                for e in ds[4]:
                    details.append(dict(**key,crossing_wib=wib(e),eligible=int(e in lead),lead_min=lead.get(e)))
                for t,(v,sl,pr,gr,y) in ds[2].items():
                    minutes.append(dict(**key,origin_wib=wib(t),co2=v,slope=sl,pir=pr,forecast=gr if gru else v,
                                        alert=int(t in alarms),crossing_next_15=int(y)))
                print(f"{name:17} {fmt(r['precision']):9} {fmt(r['recall']):6} {fmt(r['F1']):6} {r['fp']:6}   {r['detected']}/{r['eligible']}     {fmt(r['median_lead_min'])}")
    out=root/("ml15def_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    out.mkdir()
    for k,v in [("summary",results),("events",details),("validation_grid",grid),("minutes",minutes)]:
        if v:save(out/(k+".csv"),v)
    print("ML-15DEF SELESAI",out)
if __name__=="__main__":main()
