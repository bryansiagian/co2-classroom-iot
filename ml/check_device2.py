import sqlite3
c = sqlite3.connect("file:data/real_db/co2_copy.db?mode=ro", uri=True)
q = lambda s: c.execute(s).fetchall()

print("DHT 01: hari pertama NULL penuh")
for r in q("""
    SELECT substr(ts_utc,1,10), COUNT(*), SUM(temp_in_c IS NULL)
    FROM sensor_reading WHERE device_id='esp32_gd525' AND ts_utc >= '2026-11-09'
    GROUP BY 1
"""):
    print("  ", r)

print("celah > 60 detik (device, mulai, akhir, detik)")
for r in q("""
    SELECT device_id, prev, ts_utc, ROUND(dt)
    FROM (
        SELECT device_id, ts_utc,
               LAG(ts_utc) OVER (PARTITION BY device_id ORDER BY ts_utc) AS prev,
               (julianday(ts_utc) - julianday(LAG(ts_utc) OVER (PARTITION BY device_id ORDER BY ts_utc))) * 86400 AS dt
        FROM sensor_reading
        WHERE ts_utc >= '2026-11-09'
    ) WHERE dt > 60 ORDER BY dt DESC LIMIT 25
"""):
    print("  ", r)