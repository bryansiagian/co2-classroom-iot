import sys
import pandas as pd

src, dst = sys.argv[1], sys.argv[2]
d = pd.read_csv(src, parse_dates=["ts_utc"])
d["ts_utc"] = d["ts_utc"].dt.floor("min")
d = d.drop_duplicates("ts_utc").set_index("ts_utc").sort_index()
idx = pd.date_range(d.index.min(), d.index.max(), freq="min")
d = d.reindex(idx)
out = pd.DataFrame({
    "minute_utc": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "status": ["usable" if v else "missing" for v in d["co2_ppm"].notna() & d["pir"].notna()],
    "co2_ppm": d["co2_ppm"].values,
    "temp_in_c": d["temp_in_c"].values if "temp_in_c" in d else float("nan"),
    "hum_in_pct": d["hum_in_pct"].values if "hum_in_pct" in d else float("nan"),
    "pir": d["pir"].values,
})
out.to_csv(dst, index=False)
print(dst, "usable:", (out.status == "usable").sum(), "dari", len(out), "menit")