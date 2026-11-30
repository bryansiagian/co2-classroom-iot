import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from reconstruct_dht_exploratory import reconstruct


class TestReconstruction(unittest.TestCase):
    def test_preserve_source_labels_and_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "original"
            target = Path(temp) / "exploratory"
            (base / "multivariate").mkdir(parents=True)
            (base / "co2_only").mkdir(parents=True)
            fieldnames = [
                "minute_utc", "split", "status", "n_received", "n_co2", "n_temp",
                "n_hum", "n_pir", "co2_ppm", "temp_in_c", "hum_in_pct", "pir",
                "target_observed", "features_valid", "filled_co2_ppm",
                "filled_temp_in_c", "filled_hum_in_pct", "filled_pir"
            ]
            start = datetime(2026, 11, 9, tzinfo=timezone.utc)
            rows = []
            for i in range(24 * 60 * 2):
                t = start + timedelta(minutes=i)
                split = "train" if i < 24 * 60 else ("val" if i < 36 * 60 else "test")
                # Val/test DHT intentionally absent. Training has >=60 real minutes per clock hour.
                real = split == "train"
                rows.append({
                    "minute_utc": t.isoformat().replace("+00:00", "Z"),
                    "split": split, "status": "recorded", "n_received": "6",
                    "n_co2": "6", "n_temp": "6" if real else "0",
                    "n_hum": "6" if real else "0", "n_pir": "6",
                    "co2_ppm": "600", "temp_in_c": str(23+t.hour*0.1) if real else "",
                    "hum_in_pct": str(70+t.hour*0.2) if real else "",
                    "pir": "0", "target_observed": "1",
                    "features_valid": "1" if real else "0",
                    "filled_co2_ppm": "0", "filled_temp_in_c": "0",
                    "filled_hum_in_pct": "0", "filled_pir": "0"
                })
            source = base / "multivariate" / "minutes.csv"
            with source.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            with (base / "co2_only" / "minutes.csv").open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            before = source.read_bytes()
            report = reconstruct(base, target, min_hour_samples=30)
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(report["counts"]["temp_in_c"]["historical_estimate"], 1440)
            self.assertTrue(report["original_co2_labels_unchanged"])
            with (target / "multivariate" / "minutes.csv").open(newline="", encoding="utf-8") as f:
                out = list(csv.DictReader(f))
            self.assertEqual(out[-1]["temp_source"], "historical_estimate")
            self.assertEqual(out[-1]["hum_source"], "historical_estimate")
            self.assertEqual(out[-1]["target_observed"], "1")
            self.assertEqual(out[-1]["co2_ppm"], "600")
            self.assertEqual(out[-1]["features_valid"], "1")
            self.assertTrue(23 <= float(out[-1]["temp_in_c"]) <= 25.3)
            self.assertTrue(70 <= float(out[-1]["hum_in_pct"]) <= 75)
            self.assertEqual(json.loads((target / "manifest.json").read_text())["data_status"], "EXPLORATORY_ESTIMATES_NOT_SENSOR_MEASUREMENTS")

    def test_refuse_overwrite_source(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "di luar"):
                reconstruct(Path(temp), Path(temp))


if __name__ == "__main__":
    unittest.main()
