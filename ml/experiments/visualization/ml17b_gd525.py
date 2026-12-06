"""ML-17B • GD 525 • snapshot 4 Desember 2026. Baca CSV, tanpa training."""
from pathlib import Path
import argparse,shutil,zipfile
from datetime import datetime
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.dates as md
from matplotlib.patches import Rectangle
import pandas as pd
import numpy as np
D=['esp32_gd525','esp32_gd525_02']
L=['ESP32 pertama','ESP32 kedua']
ink='#12344a';blue='#12628c';orange='#b54b13';green='#007565'
plt.rcParams.update({'font.size':11,'text.color':ink,'axes.labelcolor':ink,'axes.edgecolor':'#bbcbd3','axes.spines.top':False,'axes.spines.right':False,'pdf.fonttype':42,'xtick.color':ink,'ytick.color':ink})
def need(ok,msg):
    if not ok:raise ValueError(msg)
def clock(x):
    return pd.to_datetime(x,utc=True).dt.tz_convert('Asia/Jakarta').dt.tz_localize(None)
def frame(title,note):
    fig=plt.figure(figsize=(11,7.2))
    fig.text(.055,.94,'GD 525    /    DATA UJI                                           3–4 DESEMBER 2026    •    WIB',color=blue,weight='bold',size=10)
    fig.text(.055,.87,title,weight='bold',size=18)
    fig.text(.055,.042,note,size=10,linespacing=1.45)
    return fig
def matrix(s,pir):
    fig=frame('Matriks kebingungan '+('dengan syarat gerakan PIR' if pir else 'tanpa syarat gerakan PIR'),
    'Aktual positif jika CO₂ melintasi P75 dari bawah dalam 15 menit berikutnya. Angka menunjukkan jumlah menit.\nPersentase dihitung per baris aktual. GRU memakai rerata prediksi lima seed.')
    for i,d in enumerate(D):
        for j,k in enumerate(['Persistence','GRU_mean5']):
            r=s.loc[d,k+('+PIR' if pir else '')]
            ax=fig.add_axes([.15+.46*j,.515-.345*i,.337,.206])
            ax.set(xlim=(0,2),ylim=(2,0))
            ax.set_xticks([.5,1.5],['Tanpa peringatan','Peringatan'])
            ax.set_yticks([.5,1.5],['Aktual −','Aktual +'])
            ax.tick_params(length=0,pad=7)
            for sp in ax.spines.values():sp.set_visible(False)
            ax.set_title(L[i]+'   /   '+['Persistence','GRU'][j]+f"   ·   n = {int(r.minutes)}",fontsize=11,weight='bold',pad=10)
            for y,keys in enumerate([['tn','fp'],['fn','tp']]):
                total=sum(int(r[v]) for v in keys)
                for x,key in enumerate(keys):
                    v=int(r[key]);ratio=v/total if total else 0
                    col=blue if y==x else orange
                    ax.add_patch(Rectangle((x,y),1,1,facecolor=col,alpha=.07+.90*ratio,edgecolor='white',linewidth=2))
                    fg='white' if ratio>.62 else ink
                    ax.text(x+.5,y+.39,f'{key.upper()}   {v}',ha='center',va='center',size=14,weight='bold',color=fg)
                    ax.text(x+.5,y+.73,(f'{100*ratio:.1f}%'.replace('.',',') if total else '—'),ha='center',va='center',color=fg,size=10)
    return fig
def load(root):
    path=root/'ml15def_20261204_104807_236957'
    def test(p):
        df=pd.read_csv(p)
        return df[df.split=='test'].copy()
    s=test(path/'summary.csv').set_index(['device','model'])
    need(len(s)==8 and s.index.is_unique,'Ringkasan ML-15 tidak lengkap')
    e=test(path/'events.csv');m=test(path/'minutes.csv')
    e['t']=clock(e.crossing_wib);m['t']=clock(m.origin_wib)
    pred=test(root/'ml13_five_seeds_20261204/predictions.csv')
    pred['t']=clock(pred.target_utc)
    need((pred.t-clock(pred.origin_utc)==pd.Timedelta(minutes=15)).all(),'Horizon salah')
    def subset(df,d,k):
        return df[(df.device==d)&(df.model==k)].set_index('t').sort_index()
    for (d,k),r in s.iterrows():
        q=subset(m,d,k)
        need(q.index.is_unique and len(q)==r.minutes,'Menit tidak lengkap')
        for y,z,key in [(0,0,'tn'),(0,1,'fp'),(1,0,'fn'),(1,1,'tp')]:
            need(((q.alert==z)&(q.crossing_next_15==y)).sum()==r[key],f'{d} {k} {key} berbeda')
    data=[];examples=[]
    for i,d in enumerate(D):
        u=test(root/'ml15bc_relative_20261204'/(d+'_features.csv'))
        u['t']=clock(u.minute_utc)
        c=u.set_index('t').co2_ppm.sort_index()
        p=pred[pred.device==d].set_index('t').sort_index()
        need(p.index.is_unique and len(p)==1308 and np.allclose(p.actual_ppm,c.reindex(p.index)),'Target ML-13 berbeda')
        cols=[f'gru_{n}_ppm' for n in range(42,47)]
        need(np.isfinite(p[cols+['persistence_ppm']]).all().all(),'Prediksi kosong')
        p['gru']=p[cols].mean(axis=1)
        k='GRU_mean5';r=s.loc[d,k];a=subset(m,d,k);ev=subset(e,d,k)
        hits=ev[(ev.eligible==1)&ev.lead_min.notna()]
        need(len(hits)==r.detected and len(hits)>0 and ev.eligible.sum()==r.eligible,'Periksa kejadian ML-15')
        # Exactly one reproducible example per device: closest to median, earliest on ties.
        t=(hits.lead_min-hits.lead_min.median()).abs().idxmin()
        lead=int(hits.at[t,'lead_min']);w=t-pd.Timedelta(minutes=lead)
        interval=pd.date_range(t-pd.Timedelta(minutes=15),periods=15,freq='min')
        q=a.loc[interval]
        need(q.index[q.alert==1].min()==w and c.loc[t-pd.Timedelta(minutes=1)]<r.event_ppm<=c.loc[t],'Waktu alarm atau crossing tidak cocok')
        need(np.isclose(p.at[w+pd.Timedelta(minutes=15),'gru'],a.at[w,'forecast'],atol=.001),'Prediksi ML-13 tidak sama dengan ML-15')
        times=pd.date_range(t-pd.Timedelta(minutes=30),t+pd.Timedelta(minutes=30),freq='min')
        examples.append(dict(device=d,alert_wib=w,crossing_wib=t,lead_minutes=lead,threshold_ppm=r.event_ppm,
                             measured_ppm=c.loc[t],predicted_target_wib=w+pd.Timedelta(minutes=15),prediction_ppm=a.at[w,'forecast']))
        data.append((c.reindex(times),p.reindex(times),w,t,lead,r.event_ppm))
        print(L[i],w,'->',t,lead,'menit |',p.index.isin(times).sum(),'target dalam grafik pembesaran')
    return s,data,examples
def plot(data,zoom):
    fig=frame('CO₂ aktual dan prediksi pada waktu target' if zoom else 'Waktu peringatan sebelum kenaikan CO₂',
          ('Prediksi dibuat 15 menit sebelum waktu pada sumbu horizontal. GRU adalah rerata lima seed.\nJendela ±30 menit dari kejadian terpilih per perangkat. Celah menandakan nilai yang tidak tersedia.' if zoom else
           'Contoh GRU tanpa syarat PIR dengan waktu antisipasi terdekat ke median per perangkat. Jika seri, dipilih yang paling awal.\nBatas kejadian memakai P75 data latih tiap perangkat. Peringatan dinilai dalam 15 menit sebelum kejadian.'))
    for i,(c,p,w,t,lead,level) in enumerate(data):
        ax=fig.add_axes([.105,.525-i*.342,.855,.222])
        ax.set_ylabel('CO₂ (ppm)');ax.grid(axis='y',alpha=.22)
        ax.plot(c.index,c,color=ink,lw=2,label='Terukur')
        ax.set_xlim(c.index[0],c.index[-1])
        ax.xaxis.set_major_formatter(md.DateFormatter('%H:%M'))
        ax.xaxis.set_major_locator(md.MinuteLocator(byminute=range(0,60,10)))
        ax.tick_params(labelsize=10)
        title=L[i]+t.strftime('   /   %d Des')
        if zoom:
            ax.plot(p.index,p.persistence_ppm,color=orange,ls='--',lw=1.65,label='Persistence')
            ax.plot(p.index,p.gru,color=green,lw=1.8,ls='-.',label='GRU')
        else:
            ax.axhline(level,ls='--',lw=1.3,color='#657886')
            ax.axvspan(w,t,color='#cce8e3',alpha=.6)
            for stamp,col in [(w,orange),(t,green)]:
                ax.axvline(stamp,color=col,lw=1.5)
                ax.scatter(stamp,c.loc[stamp],c=col,s=38,zorder=5)
            title+=f"   /   P75 {level:.2f} ppm".replace('.',',')
        ax.set_title(title,loc='left',weight='bold',size=11,pad=10)
        if zoom:ax.legend(ncol=3,loc='lower right',bbox_to_anchor=(1,1.01),frameon=False,fontsize=10,borderaxespad=0)
        else:
            ax.set_title(f"Peringatan {w:%H:%M}    →    Kejadian {t:%H:%M}    /    {lead} menit",loc='right',pad=10,color=green,size=11)
    return fig
def export(root,s,data=None,examples=None):
    out=root/('ml17b_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir()
    names=['4_17a_tanpa_PIR','4_17b_dengan_PIR','4_18_waktu_peringatan','4_16b_prediksi_rinci']
    with PdfPages(out/'GD525_ML17B.pdf') as book:
        for i,name in enumerate(names[:4 if data else 2]):
            fig=matrix(s,i==1) if i<2 else plot(data,i==3)
            book.savefig(fig)
            for fmt in ['pdf','png']:fig.savefig(out/(name+'.'+fmt),dpi=300)
            plt.close(fig)
    s.to_csv(out/'matriks_uji.csv',encoding='utf-8-sig')
    if examples:pd.DataFrame(examples).to_csv(out/'contoh_kejadian.csv',index=False,encoding='utf-8-sig')
    archive=shutil.make_archive(str(out),'zip',out)
    with zipfile.ZipFile(archive) as z:need(z.testzip() is None,'ZIP rusak')
    print('ML-17B SELESAI',out)
    print('ZIP:',archive)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    group=p.add_mutually_exclusive_group(required=True)
    for opt in ['check','run']:group.add_argument('--'+opt,action='store_true')
    p.add_argument('--root',type=Path,default=Path.home()/'gd525-experiments')
    args=p.parse_args()
    inputs=load(args.root)
    print('INPUT ML-17B SESUAI')
    if args.run:export(args.root,*inputs)
