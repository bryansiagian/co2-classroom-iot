#!/usr/bin/env python3
"""Imputasi retrospektif DHT22 GD 525. Python 3.10+, SQLite 3.33+.
Tanpa opsi: pratinjau. --apply: tulis dan catat. --undo RUN: pulihkan satu proses.
Rata-rata aritmetis paket valid di jam kalender WIB yang sama, per variabel.
Jangan pakai estimasi ini sebagai observasi asli atau input prediksi real-time.
"""
import argparse
import json
import math
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3 as sql

WIB = timezone(timedelta(hours=7))
ROOT = Path(__file__).resolve().parents[3]
D1, D2 = "esp32_gd525", "esp32_gd525_02"
TABLE = "gd525_dht_imputation_log"
COLUMNS = """run_id TEXT, reading_id INTEGER, received_at TEXT, hour_wib TEXT,
old_temp REAL, old_rh REAL, new_temp REAL, new_rh REAL, old_flags TEXT, new_flags TEXT,
source_device TEXT, n_temp INTEGER, n_rh INTEGER, snapshot TEXT, undone_at TEXT,
PRIMARY KEY(run_id,reading_id)"""
MARKERS = ["temp_d2_hour_imputed", "rh_d2_hour_imputed"]

def flags(s):
    v = json.loads("[]" if s is None or s == "" else s)
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError("Format quality_flags atau faults tidak valid")
    return v

def read(db, device, start, end):
    for r in db.execute("""SELECT id,received_at,temp_in_c,hum_in_pct,quality_flags,faults
        FROM sensor_reading WHERE room_id='gd525' AND device_id=? ORDER BY id""", (device,)):
        try:
            t = datetime.fromisoformat(r[1].replace("Z","+00:00"))
            if t.tzinfo is None:
                continue
            t = t.astimezone(WIB)
        except (ValueError, AttributeError, OverflowError):
            continue
        if start <= t < end:
            yield t.strftime("%Y-%m-%d %H:00"), r

def plan(db, start, end, run, snap):
    stats = {}
    for h, r in read(db, D2, start, end):
        try:
            q = [s.lower() for s in flags(r[4])]
            bad = {s.lower() for s in flags(r[5])}
        except ValueError:
            continue
        if any(s == "suspect" or s.endswith("_suspect") or "imput" in s for s in q):
            continue
        if bad - {"temperature","humidity"}:
            continue
        a = stats.setdefault(h, [[0.,0],[0.,0]])
        for i,(fault,lo,hi) in enumerate([("temperature",-10,60),("humidity",0,100)]):
            v = r[2+i]
            if fault not in bad and isinstance(v,(int,float)) and math.isfinite(v) and lo <= v <= hi:
                a[i][0] += v
                a[i][1] += 1
    missing, filled = [0,0], [0,0]
    changes = []
    for h, r in read(db, D1, start, end):
        old = list(r[2:4])
        if None not in old:
            continue
        a = stats.get(h, [[0,0],[0,0]])
        new = old.copy()
        tags = []
        for i in (0,1):
            if old[i] is None:
                missing[i] += 1
                total,n = a[i]
                if n:
                    new[i] = round(total/n, 2)
                    filled[i] += 1
                    tags.append(MARKERS[i])
        if tags:
            q = flags(r[4])
            q.extend(tag for tag in tags if tag not in q)
            changes.append((run,r[0],r[1],h,*old,*new,r[4],json.dumps(q),D2,
                            a[0][1],a[1][1],str(snap),None))
    print(f"Periode WIB {start:%d/%m/%Y %H:%M} sampai sebelum {end:%d/%m/%Y %H:%M}")
    print("Parameter     NULL awal    Dapat diisi    Tetap NULL")
    for i, name in enumerate(("Suhu","RH")):
        print(f"{name:<12}{missing[i]:>11}{filled[i]:>14}{missing[i]-filled[i]:>14}")
    print("Jumlah rekaman yang akan berubah:",len(changes))
    return changes

def apply(db, changes, run, undo):
    if not undo:
        db.execute("CREATE TEMP TABLE pending ("+COLUMNS+")")
        db.executemany("INSERT INTO pending VALUES ("+",".join(["?"]*15)+")",changes)
    db.execute("BEGIN IMMEDIATE")
    try:
        if not undo:
            db.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} ({COLUMNS})")
            db.execute(f"INSERT INTO {TABLE} SELECT * FROM pending")
        n = db.execute(f"SELECT count(*) FROM {TABLE} WHERE run_id=? AND undone_at IS NULL",(run,)).fetchone()[0]
        if not n or (not undo and n != len(changes)):
            raise ValueError("Riwayat tidak ditemukan, sudah dibatalkan, atau jumlah baris berubah.")
        src,dst = ("new","old") if undo else ("old","new")
        count = db.execute(f"""UPDATE sensor_reading AS s
            SET temp_in_c=l.{dst}_temp, hum_in_pct=l.{dst}_rh, quality_flags=l.{dst}_flags
            FROM {TABLE} AS l
            WHERE l.run_id=? AND l.undone_at IS NULL AND s.id=l.reading_id
            AND s.room_id='gd525' AND s.device_id=? AND s.received_at=l.received_at
            AND s.temp_in_c IS l.{src}_temp AND s.hum_in_pct IS l.{src}_rh
            AND s.quality_flags IS l.{src}_flags""",(run,D1)).rowcount
        if count != n:
            raise ValueError("Data berubah sejak snapshot. Seluruh perubahan dibatalkan.")
        checked = db.execute(f"""SELECT count(*) FROM {TABLE} l
            JOIN sensor_reading s ON s.id=l.reading_id
            WHERE l.run_id=? AND l.undone_at IS NULL AND s.temp_in_c IS l.{dst}_temp
            AND s.hum_in_pct IS l.{dst}_rh AND s.quality_flags IS l.{dst}_flags""",(run,)).fetchone()[0]
        if checked != n:
            raise ValueError("Verifikasi gagal. Seluruh perubahan dibatalkan.")
        if undo:
            db.execute(f"UPDATE {TABLE} SET undone_at=? WHERE run_id=? AND undone_at IS NULL",
                       (datetime.now(timezone.utc).isoformat(),run))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    print("BERHASIL —", n, "rekaman dipulihkan." if undo else "rekaman diperbarui dan diverifikasi.")
    if not undo:
        print("Untuk membatalkan di H200: python3 ~/imputasi_gd525.py --undo", run)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,default=ROOT/"backend/backend/data/co2class.db")
    p.add_argument("--start",default="2026-11-27T20:23:00+07:00")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply",action="store_true")
    mode.add_argument("--undo",metavar="RUN")
    a = p.parse_args()
    if sql.sqlite_version_info < (3,33,0):
        raise SystemExit("Gunakan SQLite 3.33 atau lebih baru.")
    os.umask(0o077)
    path = a.db.expanduser().resolve(strict=True)
    now = datetime.now(WIB)
    end = now.replace(minute=0,second=0,microsecond=0)
    start = datetime.fromisoformat(a.start)
    if start.tzinfo is None:
        raise SystemExit("Sertakan zona waktu pada --start.")
    start = start.astimezone(WIB)
    if start >= end and not a.undo:
        raise SystemExit("Belum ada jam selesai setelah waktu mulai.")
    token = now.strftime("%Y%m%d_%H%M%S_%f")
    run = a.undo or token
    write = bool(a.apply or a.undo)
    with closing(sql.connect(path.as_uri()+"?mode=ro",uri=True,timeout=15)) as source:
        if not write:
            source.execute("BEGIN")
            plan(source,start,end,run,"")
            print("PRATINJAU — database tidak diubah.")
            return
        folder = Path.home()/"gd525-dht-backups"
        folder.mkdir(mode=0o700,exist_ok=True)
        snap = folder/f"sebelum_{token}.db"
        snap.touch(exist_ok=False,mode=0o600)
        with closing(sql.connect(snap)) as copy:
            source.backup(copy,pages=512)
            if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("Pemeriksaan cadangan gagal.")
            print("Cadangan terverifikasi:",snap,flush=True)
            changes = [] if a.undo else plan(copy,start,end,run,snap)
    if not changes and not a.undo:
        print("Tidak ada perubahan yang diperlukan.")
        return
    with closing(sql.connect(path.as_uri()+"?mode=rw",uri=True,timeout=15,isolation_level=None)) as db:
        apply(db,changes,run,bool(a.undo))

if __name__ == "__main__":
    main()
