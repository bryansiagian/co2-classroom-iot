"""Evaluasi peringatan CO2 t+15 untuk REF_D1 dan T1_D2 (semua seed). Jalankan dari folder ml."""
import csv, statistics as st
from datetime import datetime, timedelta
from pathlib import Path

THRESHOLDS = (800, 1000, 1500)
H = 15
M = timedelta(minutes=1)
SOURCES = {"REF_D1": "data/processed/real/all_minutes_A.csv",
           "T1_D2": "data/processed/real/all_minutes_D2.csv"}


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def read(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def ratio(a, b):
    return a / b if b else None


def score(rows, obs, col, th):
    tp = fp = fn = 0
    warn = {}
    for r in rows:
        t = ts(r["target_utc"])
        high, pred = float(r["actual_co2_ppm"]) >= th, float(r[col]) >= th
        tp += high and pred
        fp += pred and not high
        fn += high and not pred
        origin = t - H * M
        if origin in obs:
            warn[origin] = obs[origin] < th and pred
    first = min(ts(r["target_utc"]) for r in rows)
    starts = [t for t, v in obs.items()
              if t >= first and v >= th and t - M in obs and obs[t - M] < th]
    eligible, leads = 0, []
    for s in starts:
        prior = [s - k * M for k in range(H, 0, -1)]
        if all(p in warn for p in prior):
            eligible += 1
            hit = next((p for p in prior if warn[p]), None)
            if hit:
                leads.append((s - hit) / M)
    runs = []
    for t in sorted(t for t, y in warn.items() if y):
        if runs and t - runs[-1][-1] == M:
            runs[-1].append(t)
        else:
            runs.append([t])
    known = false = 0
    for run in runs:
        n = int((run[-1] - run[0]) / M) + H
        future = [obs.get(run[0] + k * M) for k in range(1, n + 1)]
        if None not in future:
            known += 1
            false += all(v < th for v in future)
    return {"precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "F1": ratio(2 * tp, 2 * tp + fp + fn), "menit_tinggi": tp + fn,
            "event_layak": eligible, "event_terdeteksi": len(leads),
            "event_recall": ratio(len(leads), eligible),
            "lead_rata_menit": st.mean(leads) if leads else None,
            "alarm_dinilai": known, "alarm_palsu": false}


def summarize(values):
    v = [x for x in values if x is not None]
    if not v:
        return "-"
    out = f"{st.mean(v):.3f}"
    if len(v) > 1:
        out += f" ± {st.stdev(v):.3f}"
    if len(v) < len(values):
        out += f" (n={len(v)})"
    return out


table = []
for name, source in SOURCES.items():
    obs = {ts(r["minute_utc"]): float(r["co2_ppm"]) for r in read(source) if r["status"] == "usable"}
    files = sorted(Path("models/transfer").glob(f"{name}_seed*/test_predictions.csv"))
    if not files:
        raise SystemExit(f"Tidak ada prediksi untuk {name}. Jalankan dari folder ml.")
    data = [read(f) for f in files]
    for th in THRESHOLDS:
        for model, col, sets in (("Persistence", "persistence_co2_ppm", data[:1]),
                                 ("GRU", "predicted_co2_ppm", data)):
            res = [score(d, obs, col, th) for d in sets]
            row = {"skenario": name, "ambang_ppm": th, "model": model, "n_seed": len(sets)}
            row.update({k: summarize([x[k] for x in res]) for k in res[0]})
            table.append(row)
            print(" | ".join(f"{k}={v}" for k, v in row.items()))

with open("models/transfer/ringkasan_peringatan.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(table[0]))
    w.writeheader()
    w.writerows(table)
print("Tersimpan: models/transfer/ringkasan_peringatan.csv")