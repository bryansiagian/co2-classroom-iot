"""Tes offline dengan data SINTETIS; jangan dipakai sebagai hasil TA."""
import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prepare import export, prepare_profile
from train import load_rows, metrics, windows, MinMax


class TestGD525Pipeline(unittest.TestCase):
    def test_causal_fill_and_label_not_synthetic(self):
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        rows = []
        for i in range(40):
            ts = start + timedelta(minutes=i)
            value = 500.0 + i if i not in (4, 5, 6, 7, 8, 15, 16, 17, 18, 19, 20) else None
            rows.append({
                "minute_utc": ts.isoformat().replace("+00:00", "Z"), "status": "recorded",
                "n_received": 6, "n_co2": 6, "n_temp": 6, "n_hum": 6, "n_pir": 6,
                "co2_ppm": value, "temp_in_c": 25.0, "hum_in_pct": 75.0, "pir": 0,
                "target_observed": int(value is not None),
            })
        prepared, _ = prepare_profile(rows, "co2_only", max_fill=5)
        self.assertEqual([prepared[i]["filled_co2_ppm"] for i in range(4, 9)], [1]*5)
        self.assertEqual(prepared[9]["co2_ppm"], 509.0)
        self.assertFalse(prepared[4]["target_observed"])
        self.assertEqual(prepared[4]["co2_ppm"], 503.0)
        self.assertEqual(prepared[20]["co2_ppm"], None)  # gap 6 menit
        self.assertFalse(prepared[28]["filled_co2_ppm"])  # boundary split reset

    def test_read_only_export_keeps_devices_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshot.db"
            con = sqlite3.connect(path)
            con.execute("""CREATE TABLE sensor_reading (
                id INTEGER PRIMARY KEY, room_id TEXT, device_id TEXT, received_at TEXT,
                co2_ppm INTEGER, temp_in_c REAL, hum_in_pct REAL, pir INTEGER,
                faults TEXT, quality_flags TEXT)""")
            first = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
            # 240 menit, 6 record per menit per device
            for minute in range(240):
                for sec in (0, 10, 20, 30, 40, 50):
                    stamp = (first + timedelta(minutes=minute, seconds=sec)).isoformat().replace("+00:00", "Z")
                    for dev, co2 in (("esp32_gd525", 450), ("esp32_gd525_02", 750)):
                        con.execute("""INSERT INTO sensor_reading(room_id, device_id, received_at,
                                        co2_ppm, temp_in_c, hum_in_pct, pir, faults, quality_flags)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                    ("gd525", dev, stamp, co2, 25., 80., 0, "[]", "[]"))
            # DHT22 fault on first, CO2 remains usable. Fault per raw record.
            con.execute("""UPDATE sensor_reading SET temp_in_c=NULL, hum_in_pct=NULL,
                        faults='["temperature", "humidity"]'
                        WHERE device_id='esp32_gd525'""")
            con.commit()
            con.close()
            out = Path(folder) / "out"
            report = export(path, out, "gd525", "esp32_gd525_02", first, None)
            self.assertEqual(report["raw_rows"], 240*6)
            co2rows = load_rows(out / "co2_only" / "minutes.csv", "co2_only")
            multirows = load_rows(out / "multivariate" / "minutes.csv", "multivariate")
            self.assertEqual(co2rows[80]["x"][0], 750.)
            self.assertEqual(multirows[80]["x"][0], 750.)
            self.assertEqual(co2rows[80]["split"], multirows[80]["split"])
            self.assertEqual(co2rows[80]["target_observed"], True)
            self.assertEqual(co2rows[0]["target_observed"], False)  # boundary
            self.assertEqual(len(windows(co2rows, 15, 15)["train"]) > 0, True)
            scaler = MinMax.fit([r for r in co2rows if r["split"] == "train"], "co2_only")
            self.assertEqual(scaler.minimum[0], 750.)
            self.assertEqual(scaler.scale[0], 1.0)
            first_out = Path(folder) / "first"
            export(path, first_out, "gd525", "esp32_gd525", first, None)
            first_co2 = load_rows(first_out / "co2_only" / "minutes.csv", "co2_only")
            first_multi = load_rows(first_out / "multivariate" / "minutes.csv", "multivariate")
            self.assertEqual(first_co2[80]["x"][0], 450.)
            self.assertTrue(first_co2[80]["features_valid"])
            self.assertFalse(first_multi[80]["features_valid"])
            # Original database remains unchanged (read-only).
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sensor_reading").fetchone()[0], 2880)
            # Pada Windows, rename gagal bila masih ada SQLite connection terbuka.
            renamed = path.with_suffix(".checked.db")
            path.rename(renamed)
            renamed.rename(path)

    def test_metric_definitions(self):
        data = metrics([100, 110], [100, 100])
        self.assertEqual(data["MAE_ppm"], 5)
        self.assertEqual(data["RMSE_ppm"], (50 ** .5))


if __name__ == "__main__":
    unittest.main()
