#!/usr/bin/env python3
"""ML-16 GD 525. Statistik deskriptif jadwal reguler, bukan kehadiran aktual.
Waktu WIB, interval [mulai, selesai). Kosong berarti tidak diketahui.
"""
import argparse,csv,math,statistics as stat
from datetime import datetime,timedelta,timezone
from collections import defaultdict,Counter
from pathlib import Path
ROOT=Path.home()/'gd525-experiments'
WIB=timezone(timedelta(hours=7))
DEV=['esp32_gd525','esp32_gd525_02']
MODELS=['Persistence','Persistence+PIR','GRU_mean5','GRU_mean5+PIR']
N={'41TRPL1':24,'42TRPL1':30,'43TRPL1':33,'Tolikara':30,'33TI1':27,'33TK1':27}
H=[8,9,10,11,13,14,15,16]
W=[dict(zip(H,s.split())) for s in [
'- - Tolikara Tolikara Tolikara - 33TI1 33TI1',
'41TRPL1 41TRPL1 33TI1 33TI1 42TRPL1 42TRPL1 42TRPL1 42TRPL1',
'Tolikara Tolikara Tolikara Tolikara Tolikara Tolikara Tolikara Tolikara',
'Tolikara Tolikara Tolikara Tolikara 43TRPL1 43TRPL1 33TK1 33TK1',
'Tolikara Tolikara 41TRPL1 41TRPL1 33TK1 33TK1 - -']]
def check(x,msg):
    if not x:raise ValueError(msg)
def label(t):
    d,h,m=t.weekday(),t.hour,t.minute
    if d>=5:return 'akhir_pekan','',None
    k=W[d].get(h,'-')
    if k!='-' and m<50:return 'kuliah',k,N[k]
    if h==12 or (h==11 and m>=50):return 'istirahat','',None
    if k!='-' and h<16:return 'jeda','',None
    if 480<=h*60+m<1010:return 'slot_bebas','',None
    return 'luar_jam','',None
def time(x):
    t=datetime.fromisoformat(x.replace('Z','+00:00'))
    check(t.tzinfo and not t.second and not t.microsecond,x)
    return t.astimezone(WIB)
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:yield from csv.DictReader(f)
def save(p,rows):
    with p.open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
def val(x):
    if x=='':return None
    v=float(x)
    check(math.isfinite(v),x)
    return v
def div(a,b):return round(a/b,4) if b else None
def stats(rows):
    c=[r['co2'] for r in rows if r['co2'] is not None]
    p=[r['pir'] for r in rows if r['pir'] is not None]
    return dict(minutes=len(rows),co2_n=len(c),co2_mean=div(sum(c),len(c)),
                co2_median=round(stat.median(c),3) if c else None,
                co2_ge800=sum(x>=800 for x in c),pir_n=len(p),pir_active=int(sum(p)),
                pir_active_pct=div(100*sum(p),len(p)))
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    g=ap.add_mutually_exclusive_group(required=True)
    for s in ['check','run']:g.add_argument('--'+s,action='store_true')
    ap.add_argument('--features',type=Path,default=ROOT/'ml15bc_relative_20261204')
    ap.add_argument('--alerts',type=Path,default=ROOT/'ml15def_20261204_104807_236957')
    args=ap.parse_args()
    weekly=[dict(weekday=d+1,start=f'{h:02}:00',end=f'{h:02}:50',group=k,registered=N[k])
            for d,day in enumerate(W) for h,k in day.items() if k!='-']
    check(len(weekly)==35,'Jadwal salah')
    raw={};groups=defaultdict(list);sessions=defaultdict(list);counts=defaultdict(list)
    grids=[]
    for d in DEV:
        grid=[]
        for a in read(args.features/(d+'_features.csv')):
            t=time(a['minute_utc'])
            s,k,n=label(t)
            c,p=val(a['co2_ppm']),val(a['pir'])
            check(a['device']==d and (d,t) not in raw and p in (0,1,None),'Data tidak valid')
            grid.append((t,a['split']))
            r=dict(device=d,minute_wib=t.isoformat(),split=a['split'],status=s,group=k,
                   registered=n,co2=c,pir=p,pir_recent_5m=val(a['pir_recent_5m']))
            raw[d,t]=r
            groups[d,s].append(r)
            if n:
                sessions[d,t.replace(minute=0),k,n].append(r)
                counts[d,n].append(r)
        check(grid and all(b[0]-a[0]==timedelta(minutes=1) for a,b in zip(grid,grid[1:])),'Grid tidak kontinu')
        grids.append(grid)
    check(grids[0]==grids[1],'Grid perangkat berbeda')
    print('WIB',grid[0][0],'sampai',grid[-1][0], '| menit per perangkat',len(grid))
    print('Jadwal reguler per minggu: 35 sesi, 1750 menit')
    print('Perangkat       Status          Menit   CO2 rerata   PIR aktif %')
    status=[]
    for (d,s),rs in sorted(groups.items()):
        v=stats(rs)
        status.append(dict(device=d,status=s,**v))
        print(f"{d:16}{s:15}{len(rs):6} {str(v['co2_mean']):>12} {str(v['pir_active_pct']):>12}")
    bysession=[dict(device=d,start_wib=t.isoformat(),group=k,registered=n,full_slot=int(len(rs)==50),**stats(rs))
               for (d,t,k,n),rs in sorted(sessions.items())]
    bysize=[dict(device=d,registered=n,groups='|'.join(sorted({r['group'] for r in rs})),**stats(rs))
            for (d,n),rs in sorted(counts.items())]
    check(bysession,'Tidak ada sesi terjadwal')
    print('Menit kuliah berdasarkan jumlah mahasiswa terdaftar')
    for r in bysize:print(r['device'],r['registered'],r['minutes'],'menit | CO2',r['co2_mean'],'ppm')
    ag=defaultdict(Counter);seen=defaultdict(dict)
    for a in read(args.alerts/'minutes.csv'):
        t=time(a['origin_wib'])
        d,m,b=a['device'],a['model'],a['split']
        r=raw[d,t]
        check(b in ('val','test') and m in MODELS and r['split']==b and
              math.isclose(float(a['co2']),r['co2']) and float(a['pir'])==r['pir_recent_5m'],'Input ML-15 berbeda')
        y,z=int(a['crossing_next_15']),int(a['alert'])
        key=(d,b,m)
        check(t not in seen[key] and y in (0,1) and z in (0,1),'Duplikat atau label salah')
        seen[key][t]=y
        for s in (r['status'],'ALL'):
            ag[d,b,m,s][('tn','fp','fn','tp')[2*y+z]]+=1
    for d in DEV:
        for b in ['val','test']:
            ref=seen[d,b,MODELS[0]]
            check(ref and all(seen[d,b,m]==ref for m in MODELS),'Target alarm berbeda')
    alarms=[]
    for (d,b,m,s),v in sorted(ag.items()):
        tp,fp,fn,tn=[v[x] for x in ('tp','fp','fn','tn')]
        alarms.append(dict(device=d,split=b,model=m,status_at_origin=s,minutes=sum(v.values()),
                 tp=tp,fp=fp,fn=fn,tn=tn,precision=div(tp,tp+fp),recall=div(tp,tp+fn),
                 F1=div(2*tp,2*tp+fp+fn) if tp+fn else None))
    check(len({(r['device'],r['split'],r['model']) for r in alarms})==16,'Skenario tidak lengkap')
    refrows=list(read(args.alerts/'summary.csv'))
    check(len(refrows)==16,'Ringkasan ML-15 tidak lengkap')
    for r in refrows:
        v=ag[r['device'],r['split'],r['model'],'ALL']
        check(all(v[k]==int(r[k]) for k in ('tp','fp','fn','tn')),'Metrik ML15 tidak cocok')
    print('16 skenario cocok dengan ML-15. INPUT ML-16 SESUAI')
    if args.check:return
    out=ROOT/('ml16_'+datetime.now(WIB).strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir()
    for name,rows in [('weekly',weekly),('minutes',list(raw.values())),('by_status',status),
                      ('sessions',bysession),('by_size',bysize),('alerts',alarms)]:
        save(out/(name+'.csv'),rows)
    print('TEST saat kuliah | device model menit TP FP FN TN F1')
    for r in alarms:
        if r['split']=='test' and r['status_at_origin']=='kuliah':
            print(*(r[k] for k in ['device','model','minutes','tp','fp','fn','tn','F1']))
    print('ML-16 SELESAI',out)
if __name__=='__main__':main()
