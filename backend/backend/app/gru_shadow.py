"""Inferensi GRU t+15 per ESP32, terpisah dari prediksi/rekomendasi MQTT aktif.

Sumber: tabel sensor_reading, kolom received_at (UTC), agregasi 1 menit
seperti ml/pipeline/prepare.py, dengan feature ffill kausal maksimum 5 menit.
Hanya menit selesai; tidak mencampur perangkat dan tidak membuat 14 horizon semu.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

FEATURES = {
    "co2_only": ("co2_ppm",),
    "multivariate": ("co2_ppm", "temp_in_c", "hum_in_pct", "pir"),
}
RANGES = {"co2_ppm": (350.0, 5000.0), "temp_in_c": (-10.0, 60.0), "hum_in_pct": (0.0, 100.0)}

# Dipilih dari RMSE validasi tiap perangkat (bukan hasil test).
# Fallback hanya dipakai saat model/fitur prioritas tidak tersedia.
PROFILE_PRIORITY = {
    "esp32_gd525": ("multivariate", "co2_only"),
    "esp32_gd525_02": ("co2_only", "multivariate"),
}


def utc(value: str | datetime) -> datetime:
    out = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if out.tzinfo is None:
        raise ValueError("Waktu wajib memiliki zona UTC")
    return out.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return utc(value).isoformat(timespec="seconds").replace("+00:00", "Z")


def valid_number(value: Any, field: str) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return False
    if field == "pir":
        return value in (0, 1)
    lo, hi = RANGES[field]
    return lo <= value <= hi


def flag_list(raw: Any) -> list[str] | None:
    try:
        result = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return None
    return [str(x).lower() for x in result] if isinstance(result, list) else None


@dataclass(frozen=True)
class Inference:
    device_id: str
    room_id: str
    origin_ts: str
    target_ts: str
    predicted_co2_ppm: float
    profile: str
    model: str
    checkpoint_sha256: str
    lookback_minutes: int
    horizon_minutes: int
    last_observed_co2_ts: str

    def as_dict(self) -> dict:
        return vars(self).copy()


class CheckpointPredictor:
    """Memuat checkpoint asli ml/pipeline/train.py tanpa retraining."""

    def __init__(self, path: Path):
        import torch
        from torch import nn

        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"Checkpoint tidak ditemukan: {self.path}")
        self.sha256 = hashlib.sha256(self.path.read_bytes()).hexdigest()
        checkpoint = torch.load(self.path, map_location="cpu", weights_only=True)
        if checkpoint.get("architecture") != "GRU-single-t15":
            raise ValueError("Checkpoint bukan GRU-single-t15")
        self.profile = checkpoint["profile"]
        self.lookback = int(checkpoint["lookback"])
        self.horizon = int(checkpoint["horizon"])
        self.hidden = int(checkpoint["hidden"])
        self.layers = int(checkpoint["layers"])
        self.scaler = checkpoint["scaler"]
        if self.profile not in FEATURES or self.horizon != 15 or self.lookback < 1:
            raise ValueError("Konfigurasi checkpoint tidak kompatibel")
        if (self.scaler.get("type") != "minmax"
                or tuple(self.scaler.get("features", [])) != FEATURES[self.profile]
                or self.scaler.get("fitted_on") != "train_only"):
            raise ValueError("Scaler atau urutan fitur tidak cocok dengan training")
        self.minimum = [float(v) for v in self.scaler["data_min"]]
        self.scale = [float(v) for v in self.scaler["data_range"]]
        if (len(self.minimum) != len(FEATURES[self.profile])
                or len(self.scale) != len(self.minimum)
                or any(not math.isfinite(s) or s <= 0 for s in self.scale)):
            raise ValueError("Parameter MinMax tidak valid")

        class GRU(nn.Module):
            def __init__(self, n_features: int, hidden: int, layers: int):
                super().__init__()
                self.gru = nn.GRU(n_features, hidden, num_layers=layers, batch_first=True,
                                  dropout=0.2 if layers > 1 else 0.0)
                self.head = nn.Linear(hidden, 1)

            def forward(self, x):
                sequence, _ = self.gru(x)
                return self.head(sequence[:, -1]).squeeze(-1)

        self.net = GRU(len(FEATURES[self.profile]), self.hidden, self.layers)
        self.net.load_state_dict(checkpoint["state_dict"], strict=True)
        self.net.eval()
        self.torch = torch

    def predict(self, window: list[dict]) -> float:
        if len(window) != self.lookback:
            raise ValueError(f"Butuh tepat {self.lookback} baris menit, diterima {len(window)}")
        rows = []
        for minute in window:
            values = []
            for field, lo, spread in zip(FEATURES[self.profile], self.minimum, self.scale):
                value = minute.get(field)
                if not valid_number(value, field):
                    raise ValueError(f"Fitur {field} hilang/tidak valid")
                values.append((float(value) - lo) / spread)
            rows.append(values)
        x = self.torch.tensor([rows], dtype=self.torch.float32)
        with self.torch.inference_mode():
            y_scaled = float(self.net(x).item())
        prediction = y_scaled * self.scale[0] + self.minimum[0]
        if not math.isfinite(prediction):
            raise ValueError("Prediksi tidak finite")
        return prediction


class ShadowService:
    """Satu prediksi t+15 per device per menit penuh; tidak memicu rekomendasi/LED."""

    def __init__(self, db_path: Path, models_dir: Path, room_id: str = "gd525",
                 devices: tuple[str, ...] = ("esp32_gd525", "esp32_gd525_02"),
                 minimum_samples: int = 5, max_ffill: int = 5):
        if minimum_samples < 1 or max_ffill < 0:
            raise ValueError("minimum_samples dan max_ffill tidak valid")
        self.db_path = Path(db_path)
        self.models_dir = Path(models_dir)
        self.room_id = room_id
        self.devices = devices
        self.minimum_samples = minimum_samples
        self.max_ffill = max_ffill
        self.models: dict[str, dict[str, CheckpointPredictor]] = {}
        for device in devices:
            self.models[device] = {}
            for profile in ("multivariate", "co2_only"):
                path = self.models_dir / device / "models" / profile / "checkpoint.pt"
                if path.is_file():
                    self.models[device][profile] = CheckpointPredictor(path)
            if not self.models[device]:
                raise FileNotFoundError(f"Model tidak tersedia untuk {device} di {self.models_dir}")

    def _read_rows(self, device_id: str, start: datetime, end: datetime) -> list[sqlite3.Row]:
        # Koneksi read-only terpisah dari koneksi MQTT aktif.
        if not self.db_path.is_file():
            raise FileNotFoundError(self.db_path)
        with sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(
                """SELECT received_at, co2_ppm, temp_in_c, hum_in_pct, pir, faults, quality_flags
                     FROM sensor_reading
                    WHERE room_id=? AND device_id=? AND received_at>=? AND received_at<?
                    ORDER BY received_at, id""",
                (self.room_id, device_id, iso(start), iso(end)),
            ).fetchall()

    def _minute_grid(self, raw: list[sqlite3.Row], start: datetime, end: datetime) -> list[dict]:
        buckets: dict[datetime, dict[str, list[float]]] = {}
        for row in raw:
            try:
                when = utc(row["received_at"]).replace(second=0, microsecond=0)
            except (TypeError, ValueError):
                continue
            if not start <= when < end:
                continue
            flags, faults = flag_list(row["quality_flags"]), flag_list(row["faults"])
            if flags is None or faults is None:
                continue
            if any(f == "suspect" or f.endswith("_suspect") for f in flags):
                continue
            if any(f not in {"temperature", "humidity"} for f in faults):
                continue
            bucket = buckets.setdefault(when, {f: [] for f in FEATURES["multivariate"]})
            for field in FEATURES["multivariate"]:
                if (field == "temp_in_c" and "temperature" in faults) or (field == "hum_in_pct" and "humidity" in faults):
                    continue
                value = row[field]
                if valid_number(value, field):
                    bucket[field].append(float(value))

        grid = []
        minute = start
        while minute < end:
            groups = buckets.get(minute, {})
            values = {}
            for field in FEATURES["multivariate"]:
                samples = groups.get(field, [])
                if len(samples) >= self.minimum_samples:
                    values[field] = max(samples) if field == "pir" else sum(samples) / len(samples)
                else:
                    values[field] = None
            grid.append({"minute": minute, **values, "co2_observed": values["co2_ppm"] is not None})
            minute += timedelta(minutes=1)
        return grid

    def _fill(self, grid: list[dict]) -> list[dict]:
        last: dict[str, tuple[datetime, float]] = {}
        result = []
        for original in grid:
            minute = original["minute"]
            item = original.copy()
            for field in FEATURES["multivariate"]:
                if item[field] is not None:
                    last[field] = minute, float(item[field])
                elif field in last and 0 < (minute - last[field][0]).total_seconds() / 60 <= self.max_ffill:
                    item[field] = last[field][1]
            result.append(item)
        return result

    def infer_device(self, device_id: str, now: datetime | None = None) -> tuple[Inference | None, str]:
        if device_id not in self.models:
            raise ValueError(f"Device tidak dikonfigurasi: {device_id}")
        now = utc(now or datetime.now(timezone.utc))
        end = now.replace(second=0, microsecond=0)  # exclusive: menit aktif tidak ikut
        origin = end - timedelta(minutes=1)
        lookback = max(model.lookback for model in self.models[device_id].values())
        # Beberapa menit ekstra diperlukan supaya ffill di awal window juga kausal.
        start = end - timedelta(minutes=lookback + self.max_ffill)
        raw = self._read_rows(device_id, start, end)
        grid = self._fill(self._minute_grid(raw, start, end))
        input_grid = grid[-lookback:]
        # Jangan gunakan model jika tidak ada CO2 terukur pada 2 menit terakhir.
        if not any(x["co2_observed"] for x in grid[-2:]):
            return None, "no_recent_measured_co2"
        for profile in PROFILE_PRIORITY.get(device_id, ("multivariate", "co2_only")):
            model = self.models[device_id].get(profile)
            if model is None:
                continue
            window = grid[-model.lookback:]
            if all(valid_number(row.get(field), field)
                   for row in window for field in FEATURES[profile]):
                value = model.predict(window)
                return Inference(
                    device_id=device_id, room_id=self.room_id,
                    origin_ts=iso(origin), target_ts=iso(origin + timedelta(minutes=model.horizon)),
                    predicted_co2_ppm=value, profile=profile,
                    model=f"GRU-{profile}-t+{model.horizon}", checkpoint_sha256=model.sha256,
                    lookback_minutes=model.lookback, horizon_minutes=model.horizon,
                    last_observed_co2_ts=iso(max(r["minute"] for r in grid if r["co2_observed"])),
                ), "ok"
        return None, "insufficient_valid_minutes_or_features"

    def run_once(self, now: datetime | None = None, write: bool = False) -> list[dict]:
        results = []
        for device in self.devices:
            try:
                prediction, status = self.infer_device(device, now)
                result = {"device_id": device, "status": status,
                          "prediction": prediction.as_dict() if prediction else None}
                if write and prediction:
                    self.save(prediction)
                results.append(result)
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as err:
                # Satu perangkat tidak boleh menghentikan perangkat lain.
                results.append({"device_id": device, "status": "error", "error": str(err), "prediction": None})
        return results

    def save(self, prediction: Inference) -> None:
        # Hanya tabel khusus GRU. Tidak mengubah sensor_reading, prediction,
        # recommendation, MQTT, atau LED yang sudah berjalan.
        with sqlite3.connect(self.db_path, timeout=20) as conn:
            conn.execute("PRAGMA busy_timeout = 20000")
            conn.execute("""CREATE TABLE IF NOT EXISTS ml_gru_prediction (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                origin_ts TEXT NOT NULL,
                target_ts TEXT NOT NULL,
                co2_ppm REAL NOT NULL,
                profile TEXT NOT NULL,
                model TEXT NOT NULL,
                checkpoint_sha256 TEXT NOT NULL,
                lookback_minutes INTEGER NOT NULL,
                horizon_minutes INTEGER NOT NULL,
                last_observed_co2_ts TEXT NOT NULL,
                written_at TEXT NOT NULL,
                UNIQUE(room_id,device_id,origin_ts)
            )""")
            conn.execute("""INSERT INTO ml_gru_prediction (
                room_id, device_id, origin_ts, target_ts, co2_ppm, profile,
                model, checkpoint_sha256, lookback_minutes, horizon_minutes,
                last_observed_co2_ts, written_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(room_id,device_id,origin_ts) DO UPDATE SET
                target_ts=excluded.target_ts, co2_ppm=excluded.co2_ppm,
                profile=excluded.profile, model=excluded.model,
                checkpoint_sha256=excluded.checkpoint_sha256,
                lookback_minutes=excluded.lookback_minutes,
                horizon_minutes=excluded.horizon_minutes,
                last_observed_co2_ts=excluded.last_observed_co2_ts,
                written_at=excluded.written_at""", (
                prediction.room_id, prediction.device_id, prediction.origin_ts,
                prediction.target_ts, prediction.predicted_co2_ppm, prediction.profile,
                prediction.model, prediction.checkpoint_sha256,
                prediction.lookback_minutes, prediction.horizon_minutes,
                prediction.last_observed_co2_ts, iso(datetime.now(timezone.utc)),
            ))
