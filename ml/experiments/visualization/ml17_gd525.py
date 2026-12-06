"""GD 525 • visualisasi eksperimen sementara 4 Desember 2026. Hanya membaca sumber."""
import argparse,json,shutil
from datetime import datetime,timezone,timedelta
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as dates
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
import pandas as pd
from PIL import Image
P=argparse.ArgumentParser(description=__doc__)
P.add_argument('--root',type=Path,default=Path.home()/'gd525-experiments')
mode=P.add_mutually_exclusive_group(required=True)
for flag in ['check','run']:mode.add_argument('--'+flag,action='store_true')
args=P.parse_args()
root=args.root
D=['esp32_gd525','esp32_gd525_02']
L=['ESP32 pertama','ESP32 kedua']
C=['#12628c','#bb5018','#00836e','#79438b','#596576']
seeds=list(range(42,47))
folders=dict(a='ml12_random_search_20261204',b='ml13_five_seeds_20261204',c='ml14b_pair_previous_20261204',d='ml14cde_transfer_20261204',e='ml15bc_relative_20261204',f='ml15def_20261204_104807_236957',g='ml16_20261204_180730_309480')
def check(v,msg):
    if not v:raise ValueError(msg)
def read(k,file='summary',n=None):
    p=root/folders[k]/(file+'.csv')
    x=pd.read_csv(p,encoding='utf-8-sig')
    if n:check(len(x)==n,f'{p}: {len(x)} baris, harus {n}')
    return x
def local(x):return pd.to_datetime(x,utc=True).dt.tz_convert('Asia/Jakarta').dt.tz_localize(None)
def test(x):return x[x.split=='test'].copy()
def dev(x,i):return x[x.device==D[i]]
def order(x,col,keys):
    a=x.set_index(col)
    check(a.index.is_unique and set(keys)<=set(a.index),f'Periksa {col}: {list(a.index)}')
    return a.loc[keys]
a=read('a',n=60)
a.columns=[str(v).lower() for v in a.columns]
a=a.rename(columns={'rmse_ppm':'rmse','val_rmse_ppm':'rmse','val_rmse':'rmse','window':'lookback','device_id':'device'})
a['config_id']=a.config_id.astype(str).str.replace('C','',regex=False).astype(int)
b=test(read('b','predictions'))
b['time']=local(b.target_utc)
b=b.sort_values('time')
s=test(read('b','per_seed',20))
c=test(read('c',n=4))
d=test(read('d',n=16))
f=test(read('f',n=16))
g=read('g','by_status',12)
h=read('g','by_size',8)
feat=[];hist=[];mat=[]
for i,k in enumerate(D):
    u=read('e',k+'_features',9519)
    u['time']=local(u.minute_utc)
    check(u.time.diff().dropna().eq(pd.Timedelta(minutes=1)).all(),'Grid menit rusak')
    feat.append(u)
    hist.append([pd.DataFrame(json.loads((root/folders['b']/k/f'seed_{j}'/'history.json').read_text()))[['epoch','train_loss_scaled','val_RMSE_ppm']] for j in seeds])
    m=dev(a,i).pivot(index='lookback',columns='config_id',values='rmse').loc[[15,30,60],list(range(1,11))]
    check(np.isfinite(m.values).all(),'RMSE ML-12 kosong')
    mat.append(m)
    v=dev(b,i)
    check(len(v)==1308 and v.time.is_unique and np.isfinite(v[['actual_ppm','persistence_ppm']+[f'gru_{j}_ppm' for j in seeds]]).all().all(),'Prediksi tidak lengkap')
    y=u.set_index('time').loc[v.time,'co2_ppm']
    check(np.allclose(y,v.actual_ppm),'Target berbeda dari ML-15')
    print(L[i],len(v),'target | ML-14B previous',dev(c,i).n.iloc[0],'| CO2 terukur',u.co2_ppm.count())
check(dev(b,0).time.tolist()==dev(b,1).time.tolist(),'Timestamp berbeda')
check(c.n.nunique()==1 and c.n.iloc[0]==707,'Cek ML-14B previous')
models=['Persistence','Persistence+PIR','GRU_mean5','GRU_mean5+PIR']
labels=['Persistence','Persistence + PIR','GRU','GRU + PIR']
statuses=['kuliah','jeda','istirahat','slot_bebas','luar_jam','akhir_pekan']
for i in range(2):
    order(dev(s,i),'seed',seeds)
    order(dev(g,i),'status',statuses)
    order(dev(h,i),'registered',[24,27,30,33])
    order(dev(f,i),'model',models)
    order(dev(d,i),'model',['persistence','own','pooled']+(['direct','finetune'] if i else []))
for k in ['co2_only','co2_pir','multivariate']:
    check(k+'_RMSE_ppm_mean' in c and k+'_RMSE_ppm_sd' in c,'Kolom ML-14B berbeda')
print('INPUT ML-17 SESUAI')
if args.check:raise SystemExit
out=root/('ml17_'+datetime.now(timezone(timedelta(hours=7))).strftime('%Y%m%d_%H%M%S_%f'))
out.mkdir()
plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'axes.spines.left':False,'axes.edgecolor':'#bac7ce','text.color':'#173347','axes.labelcolor':'#173347','xtick.color':'#435a68','ytick.color':'#435a68','pdf.fonttype':42,'axes.unicode_minus':False})
book=PdfPages(out/'GD525_grafik.pdf')
index=[]
def start(title,n=1,cols=1):
    global fig,ax
    fig,axes=plt.subplots(n,cols,figsize=(10.6,6.2),squeeze=False)
    ax=axes.flatten()
    fig.subplots_adjust(left=.112,right=.965,top=.83,bottom=.20,hspace=.65,wspace=.36)
    fig.text(.045,.945,'GD 525    /    HASIL SEMENTARA                                      27 NOV – 4 DES 2026     •     WIB',size=9,color=C[0],weight='bold')
    fig.text(.045,.875,title,size=16,weight='bold')
    for q in ax:q.grid(axis='y',color='#e1e8ec',lw=.7);q.set_axisbelow(True)
def finish(name,note):
    num=len(index)+1
    stem=f'{num:02}_{name}'
    fig.text(.045,.046,note,fontsize=9,linespacing=1.45,color='#425b67')
    fig.savefig(out/(stem+'.png'),dpi=300)
    fig.savefig(out/(stem+'.pdf'))
    book.savefig(fig)
    plt.close(fig)
    with Image.open(out/(stem+'.png')) as im:im.verify()
    index.append(dict(file=stem,judul=fig.texts[1].get_text(),catatan=note))
    print(stem,flush=True)
def series(q,x,values,fmt='%d/%m'):
    q.xaxis.set_major_formatter(dates.DateFormatter(fmt))
    q.xaxis.set_major_locator(dates.AutoDateLocator(minticks=4,maxticks=8))
    z=pd.DataFrame(values,index=pd.DatetimeIndex(x))
    z=z.reindex(pd.date_range(z.index.min(),z.index.max(),freq='min'))
    for j,k in enumerate(z):q.plot(z.index,z[k],lw=1.05,label=k,color=C[j])
    q.margins(x=.005)
def paired(names,vals,unit,digits=1):
    q=ax[0];x=np.arange(len(names))
    for i,v in enumerate(vals):
        bars=q.bar(x+(i-.5)*.37,v,.35,label=L[i],color=C[i])
        q.bar_label(bars,fmt='%.'+str(digits)+'f',padding=3,fontsize=9)
    q.set_xticks(x,names);q.set_ylabel(unit);q.set_ylim(0,max(map(max,vals))*1.24)
    q.legend(ncol=2,frameon=False,loc='upper right')
def dots(q,names,vals,errs,i):
    y=np.arange(len(names))
    q.errorbar(vals,y,xerr=errs,fmt='o',capsize=4,color=C[i],ms=6)
    q.set_yticks(y,names);q.set_ylim(len(names)-.55,-.55)
    q.set_title(L[i],loc='left',weight='bold',fontsize=11)
    q.set_xlabel('RMSE (ppm)');q.margins(x=.22)
    q.grid(axis='x',color='#e1e8ec')
start('Riwayat konsentrasi CO₂ di ruang GD 525',2)
for i,u in enumerate(feat):
    series(ax[i],u.time,{L[i]:u.co2_ppm.to_numpy()})
    ax[i].lines[0].set_color(C[i]);ax[i].set_ylabel('CO₂ (ppm)')
    ax[i].set_title(L[i],loc='left',size=10);ax[i].set_ylim(350,1030)
    ax[i].axhline(800,color='#a65736',ls='--',lw=.9)
finish('riwayat','Data terukur per menit. Celah menunjukkan data yang tidak tersedia. Garis putus-putus menandai 800 ppm.')
start('Distribusi konsentrasi CO₂ terukur')
for i,u in enumerate(feat):
    v=u.co2_ppm.dropna()
    ax[0].hist(v,bins=np.arange(380,1020,20),weights=np.ones(len(v))*100/len(v),histtype='step',lw=2,color=C[i],label=L[i])
ax[0].set(xlabel='CO₂ (ppm)',ylabel='Persentase menit terukur (%)');ax[0].legend(frameon=False)
finish('distribusi','Lebar interval 20 ppm. Persentase dihitung terhadap jumlah menit terukur masing-masing perangkat.')
start('Kelengkapan pengamatan CO₂ per hari')
daily=[u.co2_ppm.notna().groupby(u.time.dt.date).mean()*100 for u in feat]
paired([t.strftime('%d/%m') for t in daily[0].index],daily,'Menit terukur (%)')
finish('kelengkapan','Penyebut mengikuti menit dalam periode audit. Tanggal 27 November dan 4 Desember hanya mencakup sebagian hari.')
start('Pemilihan panjang jendela masukan',1,2)
for i,m in enumerate(mat):
    q=ax[i];v=m.min(axis=1)
    q.plot([0,1,2],v,'o-',color=C[i]);q.set_xticks([0,1,2],['15 menit','30 menit','60 menit'])
    q.set_title(L[i],loc='left');q.set_ylabel('RMSE validasi (ppm)');q.margins(y=.45,x=.2)
    for j,z in enumerate(v):q.annotate(f'{z:.3f}',(j,z),xytext=(0,9),textcoords='offset points',ha='center')
finish('lookback','RMSE validasi minimum dari 10 konfigurasi per jendela, seed 42. Skala vertikal berbeda antarperangkat.')
start('Pencarian acak hiperparameter GRU',2)
for i,m in enumerate(mat):
    q=ax[i];q.grid(False);q.imshow(m,aspect='auto',cmap='Blues')
    q.set_xticks(range(10),[f'C{j:02}' for j in range(1,11)]);q.set_yticks(range(3),['15 min','30 min','60 min'])
    q.set_title(L[i],loc='left',size=10)
    for (r,j),v in np.ndenumerate(m.values):
        q.text(j,r,f'{v:.2f}',ha='center',va='center',color='white' if v>np.min(m.values)+np.ptp(m.values)*.55 else '#132e40',fontsize=9)
finish('random_search','RMSE validasi dalam ppm. Warna lebih terang menunjukkan galat lebih rendah dalam panel yang sama.')
start('Perkembangan pelatihan GRU CO₂ saja',2,2)
for i,hs in enumerate(hist):
    for j,key in enumerate(['train_loss_scaled','val_RMSE_ppm']):
        q=ax[2*i+j]
        for l,v in enumerate(hs):q.plot(v.epoch,v[key],color=C[l],label=str(seeds[l]),lw=1.3)
        q.set_title(L[i]+'  /  '+['MSE latih ternormalisasi','RMSE validasi (ppm)'][j],loc='left',size=10)
        q.set_xlabel('Epoch',labelpad=0)
fig.legend(*ax[0].get_legend_handles_labels(),loc='lower right',bbox_to_anchor=(.96,.077),ncol=5,frameon=False)
finish('pelatihan','Panjang kurva mengikuti penghentian dini setiap seed. Dua jenis galat menggunakan skala yang berbeda.')
start('CO₂ terukur dan prediksi 15 menit ke depan',2)
for i,q in enumerate(ax):
    v=dev(b,i)
    series(q,v.time,{'Terukur':v.actual_ppm.values,'Persistence':v.persistence_ppm.values,'GRU':v[[f'gru_{j}_ppm' for j in seeds]].mean(axis=1).values},'%H:%M')
    q.set_ylabel('CO₂ (ppm)');q.set_title(L[i],loc='left',size=10)
fig.legend(*ax[0].get_legend_handles_labels(),loc='lower right',bbox_to_anchor=(.97,.09),ncol=3,frameon=False)
finish('prediksi','Sumbu waktu mengikuti target uji pada 3–4 Desember. GRU merupakan rata-rata prediksi lima seed pada 1.308 waktu target.')
start('Variasi RMSE pengujian pada lima seed',1,2)
for i,q in enumerate(ax):
    v=order(dev(s,i),'seed',seeds)
    q.plot(seeds,v.RMSE_ppm,'o-',color=C[i]);q.set_xticks(seeds);q.set_xlabel('Seed');q.set_ylabel('RMSE (ppm)')
    q.axhline(dev(d,i).set_index('model').loc['persistence','RMSE_ppm'],ls='--',color=C[4])
    q.set_title(L[i],loc='left');q.margins(y=.15)
finish('seed','Garis putus-putus menunjukkan persistence. Setiap seed diuji pada 1.308 target yang sama.')
start('Perbandingan fitur GRU pada 707 target bersama',1,2)
fig.subplots_adjust(left=.16,wspace=.63)
for i,q in enumerate(ax):
    r=dev(c,i).iloc[0];keys=['co2_only','co2_pir','multivariate']
    dots(q,['Persistence','CO₂','CO₂ + PIR','Multivariat'],[r.persistence_RMSE_ppm]+[r[k+'_RMSE_ppm_mean'] for k in keys],[0]+[r[k+'_RMSE_ppm_sd'] for k in keys],i)
finish('fitur','Rerata ± SD lima seed. Multivariat mencakup CO₂, suhu, RH, dan PIR. Suhu dan RH ESP32 pertama menggunakan\nrata-rata ESP32 kedua dari jam sebelumnya. Hasil ini khusus untuk subset ML-14B.')
start('Transfer model ke ESP32 kedua')
fig.subplots_adjust(left=.24)
v=order(dev(d,1),'model',['persistence','own','direct','finetune','pooled'])
dots(ax[0],['Persistence','GRU sendiri','Transfer langsung','Fine-tuning','Gabungan + ID'],v.RMSE_ppm,v.RMSE_ppm_sd.fillna(0),1)
finish('transfer','RMSE pengujian pada 1.308 target. Titik GRU menunjukkan rerata lima seed dan garis horizontal menunjukkan ±1 SD.')
start('Perubahan CO₂ terhadap baseline dan laju kenaikan',2)
for j,q in enumerate(ax):
    us=[u[u.split=='test'] for u in feat];key=['delta_ppm','slope_5m_ppm_min'][j]
    series(q,us[0].time,{L[i]:u[key].values for i,u in enumerate(us)},'%H:%M')
    q.axhline(0,color=C[4],lw=.8);q.set_ylabel(['ΔCO₂ (ppm)','ppm/menit'][j])
    q.set_title(['Selisih terhadap P10 data latih','Laju perubahan selama lima menit'][j],size=10,loc='left')
fig.legend(*ax[0].get_legend_handles_labels(),loc='lower right',bbox_to_anchor=(.97,.09),ncol=2,frameon=False)
finish('relatif','Bagian uji pada 3–4 Desember. Nilai negatif menunjukkan konsentrasi di bawah baseline atau tren menurun.')
fv=[order(dev(f,i),'model',models) for i in range(2)]
start('Kinerja peringatan per menit pada data uji',1,2)
for i,q in enumerate(ax):
    for j,key in enumerate(['precision','recall','F1']):
        q.barh(np.arange(4)+(j-1)*.24,fv[i][key],.22,label=['Presisi','Recall','F1'][j],color=C[j])
    q.set_yticks(range(4),labels if not i else []);q.invert_yaxis();q.set_xlim(0,1);q.set_title(L[i],loc='left')
fig.subplots_adjust(left=.215,wspace=.12)
fig.legend(*ax[0].get_legend_handles_labels(),loc='lower right',bbox_to_anchor=(.97,.09),ncol=3,frameon=False)
finish('peringatan','GRU menggunakan rata-rata lima prediksi. PIR menjadi syarat tambahan untuk memberi peringatan pada varian + PIR.')
start('Deteksi kejadian dan waktu peringatan awal',1,2)
fig.subplots_adjust(left=.215,wspace=.16)
for j,q in enumerate(ax):
    for i,v in enumerate(fv):
        x=v.event_recall*100 if not j else v.median_lead_min
        bars=q.barh(np.arange(4)+(i-.5)*.34,x,.31,color=C[i],label=L[i])
        q.bar_label(bars,labels=[f'{int(r.detected)}/{int(r.eligible)}' for _,r in v.iterrows()] if not j else [f'{z:g}' for z in x],padding=4)
    q.set_yticks(range(4),labels if not j else []);q.invert_yaxis();q.set_xlim(0,[125,16][j]);q.set_xticks([0,25,50,75,100] if not j else [0,5,10,15])
    q.set_title(['Kejadian terdeteksi (%)','Median waktu awal (menit)'][j],loc='left')
fig.legend(*ax[0].get_legend_handles_labels(),loc='lower right',bbox_to_anchor=(.97,.09),ncol=2,frameon=False)
finish('kejadian','Hanya kejadian dengan 15 kesempatan peringatan lengkap. Median dihitung dari kejadian terdeteksi tiap metode.')
for j,key in enumerate(['co2_mean','pir_active_pct']):
    start(['Rata-rata CO₂ menurut jadwal ruangan','Aktivitas PIR menurut jadwal ruangan'][j])
    paired(['Kuliah','Jeda','Istirahat','Slot bebas','Luar jam','Akhir pekan'],[order(dev(g,i),'status',statuses)[key].values for i in range(2)],['CO₂ (ppm)','Menit PIR aktif (%)'][j])
    finish(['jadwal_co2','jadwal_pir'][j],'Statistik menggunakan menit dengan pembacaan valid. Ruangan di luar jadwal belum tentu kosong.')
start('Rata-rata CO₂ menurut jumlah mahasiswa terdaftar')
sizes=[24,27,30,33]
z=[order(dev(h,i),'registered',sizes) for i in range(2)]
paired([f"{k} mahasiswa\n{int(z[0].loc[k,'minutes'])} menit" for k in sizes],[v.co2_mean.values for v in z],'CO₂ (ppm)')
finish('mahasiswa','Durasi terjadwal berbeda antarkelompok. Jumlah mahasiswa terdaftar merupakan estimasi dan kehadiran aktual tidak diukur.')
book.close()
check(len(index)==16,'Jumlah grafik berbeda')
pd.DataFrame(index).to_csv(out/'daftar_grafik.csv',index=False,encoding='utf-8-sig')
archive=shutil.make_archive(str(out),'zip',out)
shutil.copyfile(archive,root/'ML17_GD525_20261204.zip.tmp')
(root/'ML17_GD525_20261204.zip.tmp').replace(root/'ML17_GD525_20261204.zip')
print('ML-17 SELESAI',out,archive)
