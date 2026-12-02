#!/usr/bin/env python3
"""ML-04/05: evaluasi model CO2 t+15 dan rekomendasi ventilasi GD525.

Input: hasil tuning run_both.py + grid menit hasil prepare.py.
- Tidak melakukan training atau mengubah CSV asli.
- Tiga model dievaluasi pada target yang sama, per device.
- Prediksi bertimestamp target t+15; peringatan diposisikan pada origin t.
- Episode crossing hanya valid bila dua menit berturut-turut terukur.
- Event recall hanya menghitung episode dengan 15 menit peluang peringatan lengkap.
- Metrik klasifikasi undefined ditulis null, bukan nol yang menyesatkan.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median

HORIZON = 15
WIB = timezone(timedelta(hours=7))
MODELS = {
    "E0_persistence": "E0_persistence_ppm",
    "E1_GRU_co2_only": "E1_gru_co2_only_ppm",
    "E2_GRU_multivariate": "E2_gru_multivariate_ppm",
}
DEVICES = ("esp32_gd525", "esp32_gd525_02")
ONE_MIN = timedelta(minutes=1)


def parse_utc(raw: str) -> datetime:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Timestamp tidak valid: {raw!r}") from exc
    if ts.tzinfo is None:
        raise ValueError(f"Timestamp tanpa zona waktu: {raw!r}")
    ts = ts.astimezone(timezone.utc)
    if ts.second or ts.microsecond:
        raise ValueError(f"Timestamp bukan grid menit: {raw!r}")
    return ts


def iso(ts: datetime | None) -> str:
    return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if ts is not None else ""


def finite_number(raw: str, name: str) -> float:
    try:
        number = float(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Nilai tidak numerik pada {name}: {raw!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"Nilai tidak finite pada {name}: {raw!r}")
    return number


def read_csv(path: Path, required: set[str]) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Tidak ditemukan: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Kolom tidak lengkap di {path}: {sorted(missing)}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"CSV kosong: {path}")
    return rows


def load_predictions(path: Path, horizon: int) -> list[dict]:
    required = {"target_utc", "actual_co2_ppm", *MODELS.values()}
    rows = read_csv(path, required)
    parsed, previous = [], None
    for r in rows:
        target = parse_utc(r["target_utc"])
        if previous is not None and target <= previous:
            raise ValueError("target_utc harus naik, unik, dan urut")
        previous = target
        item = {"target": target, "origin": target - timedelta(minutes=horizon),
                "actual": finite_number(r["actual_co2_ppm"], "actual_co2_ppm")}
        item["pred"] = {name: finite_number(r[col], col) for name, col in MODELS.items()}
        item["change_ppm"] = item["actual"] - item["pred"]["E0_persistence"]
        parsed.append(item)
    return parsed


def load_observations(path: Path) -> dict[datetime, float | None]:
    """Hanya CO2 target_observed=1 yang dianggap pengamatan asli."""
    rows = read_csv(path, {"minute_utc", "split", "target_observed", "co2_ppm"})
    observed, previous = {}, None
    for r in rows:
        ts = parse_utc(r["minute_utc"])
        if previous is not None and ts <= previous:
            raise ValueError("minute_utc harus naik, unik, dan urut")
        previous = ts
        if r["split"] != "test":
            continue
        if r["target_observed"] not in ("0", "1"):
            raise ValueError("target_observed harus 0 atau 1")
        observed[ts] = (finite_number(r["co2_ppm"], "co2_ppm")
                        if r["target_observed"] == "1" else None)
    if not observed:
        raise ValueError("Tidak ada data pada split test")
    return observed


def validate_alignment(rows: list[dict], observed: dict, horizon: int) -> None:
    for row in rows:
        ts = row["target"]
        target_value = observed.get(ts)
        if target_value is None:
            raise ValueError(f"Target tidak terukur di sumber data: {iso(ts)}")
        if abs(target_value - row["actual"]) > 1e-3:
            raise ValueError(f"Nilai CO2 aktual berbeda dari data sumber: {iso(ts)}")
        now = observed.get(row["origin"])
        if now is not None and abs(now - row["pred"]["E0_persistence"]) > 1e-3:
            raise ValueError(f"Nilai Persistence tidak sesuai CO2 saat origin: {iso(row['origin'])}")
        if row["target"] - row["origin"] != timedelta(minutes=horizon):
            raise AssertionError("Horizon tidak konsisten")


def metrices(actual: list[float], pred: list[float]) -> dict:
    if not actual:
        return {"n": 0, "MAE_ppm": None, "RMSE_ppm": None, "bias_ppm": None,
                "P90_absolute_error_ppm": None, "max_absolute_error_ppm": None}
    errors = [b - a for a, b in zip(actual, pred)]
    absolutes = sorted(abs(e) for e in errors)
    p90_pos = math.ceil(0.9 * len(absolutes)) - 1
    return {"n": len(actual), "MAE_ppm": mean(absolutes),
            "RMSE_ppm": math.sqrt(mean(e * e for e in errors)),
            "bias_ppm": mean(errors),
            "P90_absolute_error_ppm": absolutes[p90_pos],
            "max_absolute_error_ppm": absolutes[-1]}


def confusion(rows: list[dict], model: str, threshold: float) -> dict:
    tp = fp = tn = fn = 0
    for r in rows:
        actual_high = r["actual"] >= threshold
        predicted_high = r["pred"][model] >= threshold
        if actual_high and predicted_high:
            tp += 1
        elif not actual_high and predicted_high:
            fp += 1
        elif actual_high:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    specificity = tn / (tn + fp) if tn + fp else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    return {"n": len(rows), "threshold_ppm": threshold, "TP": tp, "FP": fp,
            "TN": tn, "FN": fn, "actual_positive": tp + fn,
            "predicted_positive": tp + fp, "precision": precision,
            "recall": recall, "F1": f1, "specificity": specificity}


def observed_crossings(observed: dict[datetime, float | None], threshold: float) -> tuple[list[datetime], int]:
    """Crossing dari satu menit sebelumnya yang sungguh terukur."""
    crossings = []
    high_unknown = 0
    for ts in sorted(observed):
        current = observed[ts]
        if current is None or current < threshold:
            continue
        previous = observed.get(ts - ONE_MIN)
        if previous is None:
            high_unknown += 1
        elif previous < threshold:
            crossings.append(ts)
    return crossings, high_unknown


def minute_range(first: datetime, last: datetime):
    current = first
    while current <= last:
        yield current
        current += ONE_MIN


def eligible_warning_origins(rows: list[dict], observed: dict, model: str,
                             threshold: float) -> tuple[dict[datetime, bool], set[datetime]]:
    warnings = {}
    eligible = set()
    for row in rows:
        origin = row["origin"]
        now = observed.get(origin)
        if now is None:
            continue  # Tidak mengasumsikan kondisi ruangan saat data hilang.
        eligible.add(origin)
        warnings[origin] = now < threshold and row["pred"][model] >= threshold
    return warnings, eligible


def evaluate_events(rows: list[dict], observed: dict, model: str,
                    threshold: float, horizon: int) -> tuple[dict, list[dict], list[dict]]:
    """Event-level lead time, dengan peluang prediksi lengkap untuk 15 menit sebelum crossing.

    Metrik event tidak boleh dicampur dengan confusion matrix t+15.
    """
    warnings, _ = eligible_warning_origins(rows, observed, model, threshold)
    return summarize_event_warnings(warnings, observed, model, threshold, horizon)


def summarize_event_warnings(warnings: dict[datetime, bool], observed: dict, model: str,
                             threshold: float, horizon: int) -> tuple[dict, list[dict], list[dict]]:
    """Score active and inactive warnings on known issue times, with gaps excluded."""
    starts, unknown = observed_crossings(observed, threshold)
    eligible_origins = warnings.keys()
    events = []
    detected_leads = []
    excluded = 0
    for start in starts:
        prior = list(minute_range(start - timedelta(minutes=horizon), start - ONE_MIN))
        complete = all(ts in eligible_origins for ts in prior)
        hits = [ts for ts in prior if warnings.get(ts, False)]
        first = hits[0] if hits else None
        if not complete:
            status = "excluded_incomplete_forecast_coverage"
            excluded += 1
        elif first is not None:
            status = "detected"
            detected_leads.append((start - first).total_seconds() / 60)
        else:
            status = "missed"
        events.append({"model": model, "threshold_ppm": threshold,
                       "crossing_utc": iso(start), "crossing_wib": start.astimezone(WIB).isoformat(),
                       "status": status, "issue_coverage": sum(t in eligible_origins for t in prior),
                       "required_issues": horizon,
                       "first_warning_utc": iso(first) if complete else "",
                       "lead_time_min": (start - first).total_seconds() / 60 if complete and first else ""})

    # Gabungkan peringatan berturutan menjadi satu kejadian alarm.
    warning_times = sorted(ts for ts, yes in warnings.items() if yes)
    episodes = []
    if warning_times:
        run = [warning_times[0]]
        runs = []
        for ts in warning_times[1:]:
            if ts - run[-1] == ONE_MIN:
                run.append(ts)
            else:
                runs.append(run)
                run = [ts]
        runs.append(run)
        for warning_run in runs:
            start, end = warning_run[0], warning_run[-1]
            # Seluruh lintasan aktual sepanjang durasi alarm + 15 menit harus terukur
            future = list(minute_range(start + ONE_MIN, end + timedelta(minutes=horizon)))
            future_values = [observed.get(t) for t in future]
            if any(value is None for value in future_values):
                classification = "indeterminate_missing_future_observation"
            elif any(value >= threshold for value in future_values):
                classification = "followed_by_high_co2"
            else:
                classification = "false_alarm_event"
            episodes.append({"model": model, "threshold_ppm": threshold,
                             "start_utc": iso(start), "end_utc": iso(end),
                             "duration_minutes": len(warning_run),
                             "status": classification})

    eligible_count = len(starts) - excluded
    n_detected = len(detected_leads)
    n_false = sum(ep["status"] == "false_alarm_event" for ep in episodes)
    n_known = sum(ep["status"] != "indeterminate_missing_future_observation" for ep in episodes)
    result = {
        "model": model, "threshold_ppm": threshold,
        "observed_crossing_events": len(starts), "unknown_onset_high_minutes": unknown,
        "events_eligible_full_coverage": eligible_count,
        "events_excluded_partial_coverage": excluded,
        "events_detected": n_detected, "events_missed": eligible_count - n_detected,
        "event_recall": n_detected / eligible_count if eligible_count else None,
        "lead_mean_min": mean(detected_leads) if detected_leads else None,
        "lead_median_min": median(detected_leads) if detected_leads else None,
        "lead_max_min": max(detected_leads) if detected_leads else None,
        "alert_episodes_total": len(episodes), "alert_episodes_evaluable": n_known,
        "false_alarm_episodes": n_false,
        "false_alarm_event_rate": n_false / n_known if n_known else None,
    }
    return result, events, episodes


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def plot_outputs(rows: list[dict], out: Path, threshold: float, plot_days: float) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # Sertakan tren lengkap jika kecil; cuplikan awal untuk grafik beresolusi baik.
    start = rows[0]["target"]
    subset = [r for r in rows if r["target"] <= start + timedelta(days=plot_days)]
    times = [r["target"].astimezone(WIB) for r in subset]
    fig, ax = plt.subplots(figsize=(13, 5.3))
    ax.plot(times, [r["actual"] for r in subset], label="Aktual", linewidth=1.6)
    for name, label, alpha in (("E0_persistence", "Persistence", .9),
                               ("E1_GRU_co2_only", "GRU CO2", .8),
                               ("E2_GRU_multivariate", "GRU multivariat", .8)):
        ax.plot(times, [r["pred"][name] for r in subset], label=label, alpha=alpha, linewidth=1)
    ax.axhline(threshold, linestyle="--", color="gray", linewidth=.9,
               label=f"Ambang {threshold:g} ppm")
    ax.set_title("CO2 aktual dan prediksi t+15 (waktu target, WIB)")
    ax.set_ylabel("CO2 (ppm)")
    ax.set_xlabel("Waktu target (WIB)")
    ax.legend(loc="best")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out / "co2_actual_vs_predictions.png", dpi=160)
    plt.close(fig)

    # Fokus periode sekitar perubahan aktual t+15 paling besar.
    peak = max(range(len(rows)), key=lambda i: abs(rows[i]["change_ppm"]))
    center = rows[peak]["target"]
    selected = [r for r in rows if abs((r["target"] - center).total_seconds()) <= 90 * 60]
    if len(selected) > 2:
        fig, ax = plt.subplots(figsize=(12, 5))
        t = [r["target"].astimezone(WIB) for r in selected]
        ax.plot(t, [r["actual"] for r in selected], label="Aktual", linewidth=1.8)
        for model in MODELS:
            ax.plot(t, [r["pred"][model] for r in selected], label=model, linewidth=1)
        ax.axhline(threshold, linestyle="--", color="gray", linewidth=.9)
        ax.set_xlabel("Waktu target (WIB)")
        ax.set_ylabel("CO2 (ppm)")
        ax.set_title("Periode dengan perubahan CO2 15 menit terbesar")
        ax.legend(loc="best")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(out / "largest_change_segment.png", dpi=160)
        plt.close(fig)


def run_device(predictions_path: Path, minutes_path: Path, out: Path,
               device_id: str, thresholds: list[float], horizon: int,
               rise_cutoff: float, plot_days: float, no_plots: bool) -> dict:
    rows = load_predictions(predictions_path, horizon)
    observed = load_observations(minutes_path)
    validate_alignment(rows, observed, horizon)
    out.mkdir(parents=True, exist_ok=True)

    dynamics, large_errors = [], []
    for model in MODELS:
        for group in ("all", "rise", "fall", "stable", "weekday", "weekend"):
            def included(r: dict) -> bool:
                change = r["change_ppm"]
                if group == "rise":
                    return change >= rise_cutoff
                if group == "fall":
                    return change <= -rise_cutoff
                if group == "stable":
                    return -rise_cutoff < change < rise_cutoff
                if group in ("weekday", "weekend"):
                    weekday = r["target"].astimezone(WIB).weekday() < 5
                    return weekday if group == "weekday" else not weekday
                return True
            subset = [r for r in rows if included(r)]
            dynamics.append({"device_id": device_id, "model": model, "group": group,
                             **metrices([r["actual"] for r in subset], [r["pred"][model] for r in subset])})
        for r in rows:
            large_errors.append({"device_id": device_id, "model": model, "target_utc": iso(r["target"]),
                                 "actual_co2_ppm": r["actual"], "predicted_co2_ppm": r["pred"][model],
                                 "change_15m_ppm": r["change_ppm"],
                                 "absolute_error_ppm": abs(r["actual"] - r["pred"][model])})
    large_errors.sort(key=lambda r: r["absolute_error_ppm"], reverse=True)
    write_csv(out / "errors_by_dynamics.csv", dynamics, list(dynamics[0]))
    write_csv(out / "largest_errors.csv", large_errors[:30], list(large_errors[0]))

    classification, event_metrics, event_rows, alert_rows = [], [], [], []
    for threshold in thresholds:
        for model in MODELS:
            classification.append({"device_id": device_id, "model": model,
                                   **confusion(rows, model, threshold)})
            event, events, alerts = evaluate_events(rows, observed, model, threshold, horizon)
            event_metrics.append({"device_id": device_id, **event})
            event_rows.extend({"device_id": device_id, **e} for e in events)
            alert_rows.extend({"device_id": device_id, **a} for a in alerts)
    write_csv(out / "threshold_classification.csv", classification, list(classification[0]))
    write_csv(out / "event_metrics.csv", event_metrics, list(event_metrics[0]))
    write_csv(out / "crossing_events.csv", event_rows,
              ["device_id", "model", "threshold_ppm", "crossing_utc", "crossing_wib",
               "status", "issue_coverage", "required_issues", "first_warning_utc", "lead_time_min"])
    write_csv(out / "alert_episodes.csv", alert_rows,
              ["device_id", "model", "threshold_ppm", "start_utc", "end_utc", "duration_minutes", "status"])
    if not no_plots:
        plot_outputs(rows, out, 1000 if 1000 in thresholds else thresholds[0], plot_days)

    report = {"device_id": device_id, "horizon_minutes": horizon, "test_targets": len(rows),
              "test_first_target_utc": iso(rows[0]["target"]),
              "test_last_target_utc": iso(rows[-1]["target"]),
              "thresholds_ppm": thresholds,
              "observed_test_minutes": sum(v is not None for v in observed.values()),
              "error_groups": dynamics, "classification": classification,
              "event_metrics": event_metrics,
              "method": {
                  "forecast_origin": "target_utc - horizon_minutes",
                  "binary_classification": "forecasted CO2(t+15)>=threshold vs actual CO2(t+15)>=threshold",
                  "early_warning": "CO2(t) measured < threshold AND forecast CO2(t+15) >= threshold",
                  "crossing": "consecutive observed minutes previous<threshold and current>=threshold",
                  "event_recall": "only episodes with all horizon prior forecast origins and observed CO2 available",
                  "alert_false_alarm": "alarm episode not followed by measured CO2>=threshold within 15 minutes; incomplete future excluded",
                  "unavailable_denominator": "null; do not report as 0 or success",
                  "no_retraining": True,
              }}
    (out / "evaluation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True,
                        help="Folder output dual_device_tuning")
    parser.add_argument("--first", type=Path, required=True,
                        help="Folder input dataset esp32_gd525, mengandung co2_only/minutes.csv")
    parser.add_argument("--second", type=Path, required=True,
                        help="Folder input dataset esp32_gd525_02")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--thresholds", nargs="+", type=int, default=[800, 1000, 1500])
    parser.add_argument("--horizon", type=int, default=HORIZON)
    parser.add_argument("--change-cutoff", type=float, default=50.0,
                        help="Batas kenaikan/penurunan CO2 pada 15 menit (ppm)")
    parser.add_argument("--plot-days", type=float, default=2.0)
    parser.add_argument("--no-plots", action="store_true", help="Tidak memerlukan matplotlib")
    args = parser.parse_args()
    if args.horizon < 1 or args.plot_days <= 0 or args.change_cutoff <= 0:
        parser.error("horizon, plot-days, change-cutoff harus > 0")
    if not args.thresholds or any(t <= 0 for t in args.thresholds) or len(args.thresholds) != len(set(args.thresholds)):
        parser.error("thresholds harus positif dan unik")
    if args.out.resolve() == args.root.resolve():
        parser.error("Folder --out harus berbeda dari --root agar hasil tuning tidak tertimpa")

    reports = {}
    all_classification, all_events, all_errors = [], [], []
    for name, data_dir in zip(DEVICES, (args.first, args.second)):
        print(f"\n=== Evaluasi {name} ===", flush=True)
        report = run_device(args.root / name / "predictions_test.csv",
                            data_dir / "co2_only" / "minutes.csv",
                            args.out / name, name, args.thresholds, args.horizon,
                            args.change_cutoff, args.plot_days, args.no_plots)
        reports[name] = {"test_targets": report["test_targets"],
                         "first_target_utc": report["test_first_target_utc"],
                         "last_target_utc": report["test_last_target_utc"]}
        all_classification.extend(report["classification"])
        all_events.extend(report["event_metrics"])
        all_errors.extend(report["error_groups"])
        print(f"  test targets: {report['test_targets']}", flush=True)
        for event in report["event_metrics"]:
            if event["threshold_ppm"] == 1000:
                print(f"  {event['model']}: crossing={event['observed_crossing_events']}, "
                      f"eligible={event['events_eligible_full_coverage']}, "
                      f"detected={event['events_detected']}, "
                      f"lead_mean={event['lead_mean_min']}", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "both_classification.csv", all_classification, list(all_classification[0]))
    write_csv(args.out / "both_event_metrics.csv", all_events, list(all_events[0]))
    write_csv(args.out / "both_error_groups.csv", all_errors, list(all_errors[0]))
    summary = {"status": "evaluation_completed", "no_retraining": True,
               "model_training": "separate_per_device", "horizon": args.horizon,
               "thresholds_ppm": args.thresholds, "devices": reports,
               "notes": ["Events and metrics are evaluated separately per device.",
                         "No event recall/lead is claimed when eligible event count is zero.",
                         "Original measurement provenance stays in source manifests."]}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nEvaluasi selesai. Output: {args.out.resolve()}", flush=True)


if __name__ == "__main__":
    main()
