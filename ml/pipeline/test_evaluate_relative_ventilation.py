import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from audit_shared_period import DEVICES
from evaluate_relative_ventilation import ONE_MIN, issue_context, run, warnings_for
from prepare import iso, write_minutes


class TestRelativeVentilation(unittest.TestCase):
    def test_pir_gate_has_same_denominator_and_uses_no_future_motion(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        co2 = {start + i * ONE_MIN: 500 + 5 * i for i in range(8)}
        pir = {ts: 0 for ts in co2}
        issue = start + 5 * ONE_MIN
        pir[issue + ONE_MIN] = 1
        context = issue_context(co2, pir)
        estimates = {ts: 590 for ts in context}
        without = warnings_for(context, estimates, 620, 580, 1.0, False)
        with_pir = warnings_for(context, estimates, 620, 580, 1.0, True)
        self.assertEqual(without.keys(), with_pir.keys())
        self.assertTrue(without[issue])
        self.assertFalse(with_pir[issue])
        self.assertTrue(with_pir[issue + ONE_MIN])
        pir[issue] = None
        self.assertNotIn(issue, issue_context(co2, pir))

    def test_saved_predictions_match_observations_and_both_pir_variants_are_scored(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prepared, predictions = root / "minutes", root / "predictions"
            predictions.mkdir()
            targets = [start + minute * ONE_MIN for minute in range(160, 215)]
            for device in DEVICES:
                rows = []
                for i in range(215):
                    rows.append({"minute_utc": iso(start + i * ONE_MIN),
                                 "split": "train" if i < 80 else "val" if i < 140 else "test",
                                 "target_observed": 1, "co2_ppm": 450 + 9 * (i % 40),
                                 "pir": int(i % 40 >= 20), "filled_pir": 0})
                write_minutes(prepared / device / "co2_only/minutes.csv", rows)
                write_minutes(prepared / device / "multivariate/minutes.csv", rows)
                with (predictions / f"{device}_predictions_test.csv").open("w", newline="") as fp:
                    writer = csv.writer(fp)
                    writer.writerow(["target_utc", "actual_co2_ppm", "persistence_ppm", "gru_own_ppm"])
                    for ts in targets:
                        idx = (ts - start) // ONE_MIN
                        writer.writerow([iso(ts), rows[idx]["co2_ppm"], rows[idx-15]["co2_ppm"], 700])
            (prepared / "shared_test_targets_co2_only.csv").write_text(
                "target_ts_utc\n" + "\n".join(map(iso, targets)) + "\n", encoding="utf-8",
            )

            report = run(prepared, predictions, root / "output")
            self.assertEqual(report["shared_test_issue_times"], 55)
            for result in report["devices"].values():
                self.assertEqual(len(result["metrics"]), 4)
                self.assertEqual({row["events_eligible_full_coverage"] for row in result["metrics"]}, {1})
            self.assertTrue((root / "output/event_metrics.csv").is_file())

            bad = predictions / f"{DEVICES[0]}_predictions_test.csv"
            bad.write_text(bad.read_text(encoding="utf-8").replace(",450,", ",451,", 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "CO2 aktual tidak cocok"):
                run(prepared, predictions, root / "output")


if __name__ == "__main__":
    unittest.main()
