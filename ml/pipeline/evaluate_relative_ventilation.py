#!/usr/bin/env python3
"""Offline evaluation of data-relative CO2 rise warnings with and without PIR."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from statistics import quantiles

from audit_shared_period import DEVICES, HORIZON
from evaluate_ventilation import (
    ONE_MIN, finite_number, iso, parse_utc, read_csv, summarize_event_warnings, write_csv,
)

SLOPE_MINUTES = 5
PIR_MINUTES = 5
MODELS = {"persistence": "persistence_ppm", "gru_own": "gru_own_ppm"}
DEFAULT_PARAMS = (0.70, 1.0)


def load_minutes(directory: Path) -> tuple[dict, dict]:
    co2_rows = read_csv(directory / "co2_only/minutes.csv", {"minute_utc", "split", "co2_ppm", "target_observed"})
    pir_rows = read_csv(directory / "multivariate/minutes.csv", {"minute_utc", "split", "pir", "filled_pir"})
    co2 = {split: {} for split in ("train", "val", "test")}
    pir = {split: {} for split in co2}
    for measurement, motion in zip(co2_rows, pir_rows, strict=True):
        ts = parse_utc(measurement["minute_utc"])
        split = measurement["split"]
        if (measurement["minute_utc"], split) != (motion["minute_utc"], motion["split"]):
            raise ValueError(f"Grid CO2 dan PIR berbeda pada {iso(ts)}")
        if split not in co2 or ts in co2[split]:
            raise ValueError(f"Split atau timestamp tidak valid pada {iso(ts)}")
        co2[split][ts] = (finite_number(measurement["co2_ppm"], "co2_ppm")
                          if measurement["target_observed"] == "1" else None)
        # DHT may be missing even if PIR is valid. Do not fill missing motion.
        raw_pir = float(motion["pir"]) if motion["pir"] and motion["filled_pir"] == "0" else None
        pir[split][ts] = int(raw_pir) if raw_pir in (0, 1) else None
    return co2, pir


def issue_context(co2: dict, pir: dict) -> dict[datetime, tuple[float, float, bool]]:
    context = {}
    for ts, current in co2.items():
        history = [co2.get(ts - i * ONE_MIN) for i in range(SLOPE_MINUTES + 1)]
        motion = [pir.get(ts - i * ONE_MIN) for i in range(PIR_MINUTES)]
        if any(value is None for value in history + motion):
            continue
        rate = (current - history[-1]) / SLOPE_MINUTES
        context[ts] = (current, rate, any(motion))
    return context


def warnings_for(context: dict, estimates: dict, event_level: float, alert_level: float,
                 min_rate: float, require_pir: bool) -> dict[datetime, bool]:
    return {
        ts: current < event_level and estimates[ts] >= alert_level and rate >= min_rate
            and (motion or not require_pir)
        for ts, (current, rate, motion) in context.items()
    }


def calibrate(context: dict, observed: dict, baseline: float, event_level: float) -> tuple[float, float, str]:
    estimates = {ts: values[0] for ts, values in context.items()}
    best = None
    selection = DEFAULT_PARAMS
    for ratio in (0.50, 0.70, 0.85):
        alert_level = baseline + (event_level - baseline) * ratio
        for rate in (0.5, 1.0, 2.0, 4.0):
            warnings = warnings_for(context, estimates, event_level, alert_level, rate, False)
            report, _, _ = summarize_event_warnings(warnings, observed, "validation", event_level, HORIZON)
            if report["event_recall"] is None:
                return *DEFAULT_PARAMS, "preset_no_evaluable_validation_event"
            recall = report["event_recall"]
            evaluable = report["alert_episodes_evaluable"]
            false_alarms = report["false_alarm_episodes"]
            precision = (evaluable - false_alarms) / evaluable if evaluable else 0.0
            f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
            score = (f1, recall, -false_alarms, -report["alert_episodes_total"], ratio, rate)
            if best is None or score > best:
                best, selection = score, (ratio, rate)
    return *selection, "validation_persistence_harmonic_event_score"


def load_estimates(path: Path, observed: dict, audited: list[datetime]) -> dict:
    rows = read_csv(path, {"target_utc", "actual_co2_ppm", *MODELS.values()})
    targets = [parse_utc(row["target_utc"]) for row in rows]
    if targets != audited:
        raise ValueError(f"Timestamp prediksi tidak cocok dengan audit: {path}")
    estimates = {}
    for ts, row in zip(targets, rows):
        actual = finite_number(row["actual_co2_ppm"], "actual_co2_ppm")
        if observed.get(ts) is None or abs(observed[ts] - actual) > 1e-3:
            raise ValueError(f"CO2 aktual tidak cocok dengan audit pada {iso(ts)}: {path}")
        estimates[ts - HORIZON * ONE_MIN] = {model: finite_number(row[column], column) for model, column in MODELS.items()}
    return estimates


def run(prepared: Path, predictions: Path, out: Path) -> dict:
    report = {
        "horizon_minutes": HORIZON, "slope_minutes": SLOPE_MINUTES,
        "pir_recent_minutes": PIR_MINUTES, "baseline_train_percentile": 10,
        "event_level_train_percentile": 75, "devices": {},
        "notes": [
            "Train-only percentiles are exploratory, data-relative CO2 levels.",
            "Validation uses persistence and the harmonic mean of crossing recall and alarm precision. Both models and PIR variants use those fixed parameters.",
            "PIR indicates movement. Occupancy and ventilation effectiveness require independent observations.",
        ],
    }
    audited = [parse_utc(row["target_ts_utc"]) for row in read_csv(
        prepared / "shared_test_targets_co2_only.csv", {"target_ts_utc"},
    )]
    if any(right <= left for left, right in zip(audited, audited[1:])):
        raise ValueError("Timestamp audit harus unik dan urut")
    datasets, overlap = {}, {ts - HORIZON * ONE_MIN for ts in audited}
    for key in DEVICES:
        co2, pir = load_minutes(prepared / key)
        estimates = load_estimates(predictions / f"{key}_predictions_test.csv", co2["test"], audited)
        context = issue_context(co2["test"], pir["test"])
        overlap &= context.keys()
        datasets[key] = (co2, pir, estimates, context)

    report["audited_test_targets_per_device"] = len(audited)
    report["shared_test_issue_times"] = len(overlap)
    report["test_issue_times_excluded_for_sensor_coverage"] = len(audited) - len(overlap)
    if not overlap:
        raise ValueError("Tidak ada waktu uji bersama dengan histori CO2 dan PIR terukur")

    events, alarms, metrics_rows = [], [], []
    for key, (co2, pir, estimates, context) in datasets.items():
        training = [value for value in co2["train"].values() if value is not None]
        if len(training) < 2:
            raise ValueError(f"Data CO2 terukur pada train terlalu sedikit: {key}")
        percentiles = quantiles(training, n=100, method="inclusive")
        baseline, event_level = percentiles[9], percentiles[74]
        if event_level <= baseline:
            raise ValueError(f"Data CO2 train tidak mendukung ambang kenaikan relatif: {key}")
        ratio, min_rate, selection = calibrate(issue_context(co2["val"], pir["val"]), co2["val"], baseline, event_level)
        alert_level = baseline + (event_level - baseline) * ratio
        shared_context = {ts: context[ts] for ts in sorted(overlap)}
        result = {
            "baseline_ppm": baseline, "event_level_ppm": event_level, "event_delta_ppm": event_level - baseline,
            "alert_delta_ppm": alert_level - baseline, "min_slope_ppm_per_minute": min_rate,
            "parameter_selection": selection, "metrics": [],
        }
        for model in MODELS:
            values = {ts: estimates[ts][model] for ts in shared_context}
            for require_pir in (False, True):
                name = model + ("_with_pir" if require_pir else "_co2_only")
                warnings = warnings_for(shared_context, values, event_level, alert_level, min_rate, require_pir)
                summary, crossings, episodes = summarize_event_warnings(warnings, co2["test"], name, event_level, HORIZON)
                result["metrics"].append(summary)
                metrics_rows.append({"device_id": key, **summary})
                events.extend({"device_id": key, **row} for row in crossings)
                alarms.extend({"device_id": key, **row} for row in episodes)
        report["devices"][key] = result

    write_csv(out / "event_metrics.csv", metrics_rows, list(metrics_rows[0]))
    write_csv(out / "crossing_events.csv", events, ["device_id", "model", "threshold_ppm", "crossing_utc", "crossing_wib",
                                                   "status", "issue_coverage", "required_issues", "first_warning_utc", "lead_time_min"])
    write_csv(out / "alert_episodes.csv", alarms, ["device_id", "model", "threshold_ppm", "start_utc", "end_utc", "duration_minutes", "status"])
    (out / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", required=True, type=Path)
    parser.add_argument("--predictions", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = run(args.prepared, args.predictions, args.out)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
