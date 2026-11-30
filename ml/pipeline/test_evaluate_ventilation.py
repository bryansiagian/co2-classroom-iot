"""Unit test ML-04/05. Gunakan data sintetis; tidak membutuhkan database H200."""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evaluate_ventilation import (
    confusion, evaluate_events, iso, load_observations, load_predictions,
    metrices, observed_crossings, run_device, validate_alignment,
)

START = datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)


def sample_data():
    """CO2 melintasi 1000 pada menit ke-30; forecast berasal dari 15m sebelumnya."""
    history = {START + timedelta(minutes=i):
               (1100.0 if 30 <= i <= 33 else 500.0) for i in range(61)}
    rows = []
    for i in range(15, 61):
        origin = START + timedelta(minutes=i - 15)
        actual = history[START + timedelta(minutes=i)]
        forecasts = {
            "E0_persistence": history[origin],
            "E1_GRU_co2_only": actual,
            "E2_GRU_multivariate": (1100.0 if i - 15 in (10, 20, 21, 22) else 500.0),
        }
        rows.append({"target": START + timedelta(minutes=i),
                     "origin": origin, "actual": actual,
                     "pred": forecasts, "change_ppm": actual - history[origin]})
    return history, rows


class TestEvaluateVentilation(unittest.TestCase):
    def test_binary_metric_on_target_timestamp(self):
        _, rows = sample_data()
        result = confusion(rows, "E1_GRU_co2_only", 1000)
        self.assertEqual(result["TP"], 4)
        self.assertEqual(result["FN"], 0)
        self.assertEqual(result["FP"], 0)
        self.assertEqual(result["TN"], 42)
        self.assertEqual(result["F1"], 1)

    def test_missing_positives_return_undefined_not_fake_perfect(self):
        _, rows = sample_data()
        result = confusion(rows, "E0_persistence", 1500)
        self.assertEqual(result["actual_positive"], 0)
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["F1"])

    def test_crossing_lead_and_false_alarm(self):
        observations, rows = sample_data()
        starts, unknown = observed_crossings(observations, 1000)
        self.assertEqual(starts, [START + timedelta(minutes=30)])
        self.assertEqual(unknown, 0)
        result, events, alarms = evaluate_events(rows, observations, "E2_GRU_multivariate", 1000, 15)
        self.assertEqual(result["events_eligible_full_coverage"], 1)
        self.assertEqual(result["events_detected"], 1)
        self.assertEqual(result["lead_mean_min"], 10)
        self.assertEqual(result["alert_episodes_total"], 2)
        self.assertEqual(result["false_alarm_episodes"], 1)
        self.assertEqual(events[0]["first_warning_utc"], iso(START + timedelta(minutes=20)))
        self.assertTrue(any(a["status"] == "false_alarm_event" for a in alarms))

    def test_incomplete_forecast_window_not_counted_as_missed(self):
        observations, rows = sample_data()
        # origin menit 17 dihapus: episode tetap diketahui, tetapi peluang alarm tidak lengkap.
        rows = [r for r in rows if r["origin"] != START + timedelta(minutes=17)]
        result, events, _ = evaluate_events(rows, observations, "E2_GRU_multivariate", 1000, 15)
        self.assertEqual(result["observed_crossing_events"], 1)
        self.assertEqual(result["events_eligible_full_coverage"], 0)
        self.assertEqual(result["events_excluded_partial_coverage"], 1)
        self.assertEqual(result["events_missed"], 0)
        self.assertIsNone(result["event_recall"])
        self.assertEqual(events[0]["status"], "excluded_incomplete_forecast_coverage")

    def test_gap_does_not_create_fake_crossing(self):
        obs = {START: 500.0, START + timedelta(minutes=1): None,
               START + timedelta(minutes=2): 1200.0,
               START + timedelta(minutes=3): 1250.0}
        starts, unknown = observed_crossings(obs, 1000)
        self.assertEqual(starts, [])
        self.assertEqual(unknown, 1)

    def test_validation_matches_original_co2(self):
        obs, rows = sample_data()
        validate_alignment(rows, obs, 15)
        rows[0]["actual"] += 20
        with self.assertRaisesRegex(ValueError, "berbeda"):
            validate_alignment(rows, obs, 15)

    def test_run_device_exports_complete_files(self):
        observations, rows = sample_data()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pred_path = root / "predictions_test.csv"
            minutes = root / "minutes.csv"
            with pred_path.open("w", encoding="utf-8", newline="") as fp:
                writer = csv.writer(fp)
                writer.writerow(["target_utc", "actual_co2_ppm", "E0_persistence_ppm",
                                 "E1_gru_co2_only_ppm", "E2_gru_multivariate_ppm"])
                for r in rows:
                    writer.writerow([iso(r["target"]), r["actual"],
                                     r["pred"]["E0_persistence"], r["pred"]["E1_GRU_co2_only"],
                                     r["pred"]["E2_GRU_multivariate"]])
            with minutes.open("w", encoding="utf-8", newline="") as fp:
                writer = csv.writer(fp)
                writer.writerow(["minute_utc", "split", "target_observed", "co2_ppm"])
                for ts, co2 in observations.items():
                    writer.writerow([iso(ts), "test", 1, co2])
            result = run_device(pred_path, minutes, root / "output", "esp32_gd525",
                                [800, 1000, 1500], 15, 50.0, 1, True)
            self.assertEqual(result["test_targets"], 46)
            for name in ("evaluation.json", "errors_by_dynamics.csv", "largest_errors.csv",
                         "threshold_classification.csv", "event_metrics.csv",
                         "crossing_events.csv", "alert_episodes.csv"):
                self.assertTrue((root / "output" / name).is_file(), name)
            self.assertEqual(len(result["classification"]), 9)
            self.assertEqual(len(result["event_metrics"]), 9)

    def test_error_metrics(self):
        v = metrices([500, 600], [510, 580])
        self.assertEqual(v["MAE_ppm"], 15)
        self.assertAlmostEqual(v["RMSE_ppm"], (250 ** .5))
        self.assertEqual(v["bias_ppm"], -5)


if __name__ == "__main__":
    unittest.main()
