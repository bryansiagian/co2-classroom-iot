import sqlite3

c = sqlite3.connect("file:data/real_db/co2_copy.db?mode=ro", uri=True)
q = lambda s: c.execute(s).fetchall()

print("1) per perangkat: (device, NULL suhu, total, awal, akhir)")
for r in q("""
    SELECT device_id, SUM(temp_in_c IS NULL), COUNT(*), MIN(ts_utc), MAX(ts_utc)
    FROM sensor_reading GROUP BY 1
"""):
    print("  ", r)

print("2) per hari sejak 25 Nov: (device, hari, total, NULL suhu)")
for r in q("""
    SELECT device_id, substr(ts_utc,1,10), COUNT(*), SUM(temp_in_c IS NULL)
    FROM sensor_reading WHERE ts_utc >= '2026-11-25' GROUP BY 1,2
"""):
    print("  ", r)

print("3) interval sampling: (device, jumlah, rata2 detik, median kasar detik)")
for r in q("""
    SELECT device_id, COUNT(*), ROUND(AVG(dt),1), ROUND(MAX(dt),1)
    FROM (
        SELECT device_id,
               (julianday(ts_utc) - julianday(LAG(ts_utc) OVER (PARTITION BY device_id ORDER BY ts_utc))) * 86400 AS dt
        FROM sensor_reading
    )
    WHERE dt IS NOT NULL GROUP BY 1
"""):
    print("  ", r)