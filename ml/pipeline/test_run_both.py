"""Tes offline untuk agregasi hasil eksperimen dua ESP32."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from run_both import MODEL_COLUMNS, load_predictions, summarize_predictions, verify_source


class TestRunBoth(unittest.TestCase):
    def test_metrics_groups_and_weekday_wib(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "predictions_test.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["target_utc", "actual_co2_ppm", *MODEL_COLUMNS.values()])
                # Minggu UTC 18.00 = Senin 01.00 WIB.
                writer.writerow(["2026-11-29T18:00:00Z", 100, 90, 100, 110])
                # Minggu UTC 15.00 = Minggu 22.00 WIB.
                writer.writerow(["2026-11-29T15:00:00Z", 105, 105, 100, 110])
            with self.assertRaisesRegex(ValueError, "menaik"):
                load_predictions(path)
            # Pastikan urutan timestamp meningkat.
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["target_utc", "actual_co2_ppm", *MODEL_COLUMNS.values()])
                writer.writerow(["2026-11-29T15:00:00Z", 105, 105, 100, 110])
                writer.writerow(["2026-11-29T18:00:00Z", 100, 90, 100, 110])
            rows = load_predictions(path)
            self.assertEqual([r["day_type"] for r in rows], ["weekend", "weekday"])
            self.assertEqual(summarize_predictions(rows)["models"]["E0_persistence"]["MAE_ppm"], 5.0)

    def test_source_manifest_and_profile_presence(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "co2_only").mkdir()
            (base / "multivariate").mkdir()
            (base / "co2_only" / "minutes.csv").write_text("dummy\n", encoding="utf-8")
            (base / "multivariate" / "minutes.csv").write_text("dummy\n", encoding="utf-8")
            (base / "manifest.json").write_text(json.dumps({
                "data_status": "EXPLORATORY_ESTIMATES_NOT_SENSOR_MEASUREMENTS",
                "method": "historical median"
            }), encoding="utf-8")
            result = verify_source(base)
            self.assertEqual(result["reconstruction_method"], "historical median")
            self.assertEqual(len(result["manifest_sha256"]), 64)

    def test_no_rows(self):
        self.assertEqual(summarize_predictions([]), {"n": 0, "models": {}})


if __name__ == "__main__":
    unittest.main()
