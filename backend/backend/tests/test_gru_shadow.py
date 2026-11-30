"""Pengujian inferensi t+15 dan pemisahan dua ESP32 (data sintetis, bukan hasil lapangan)."""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.gru_shadow import CheckpointPredictor, ShadowService  # noqa: E402


BASE = datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)


def make_checkpoint(root: Path, device: str, profile: str, *, bias: float):
    features = ["co2_ppm"] if profile == "co2_only" else ["co2_ppm", "temp_in_c", "hum_in_pct", "pir"]
    net_gru = nn.GRU(input_size=len(features), hidden_size=4, num_layers=1, batch_first=True)
    head = nn.Linear(4, 1)
    with torch.no_grad():
        for p in net_gru.parameters():
            p.zero_()
        head.weight.zero_()
        head.bias.fill_(bias)
    path = root / device / "models" / profile / "checkpoint.pt"
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "state_dict": {**{"gru." + k: v for k, v in net_gru.state_dict().items()},
                       **{"head." + k: v for k, v in head.state_dict().items()}},
        "architecture": "GRU-single-t15",
        "profile": profile,
        "lookback": 60,
        "horizon": 15,
        "hidden": 4,
        "layers": 1,
        "scaler": {"type": "minmax", "features": features,
                   "data_min": [400.0] + ([20.0, 50.0, 0.0] if profile == "multivariate" else []),
                   "data_range": [1000.0] + ([20.0, 50.0, 1.0] if profile == "multivariate" else []),
                   "fitted_on": "train_only"},
    }, path)
    return path


def make_db(path: Path, *, short_second: bool = False):
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE sensor_reading (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT, device_id TEXT, received_at TEXT,
            co2_ppm REAL, temp_in_c REAL, hum_in_pct REAL, pir INTEGER,
            faults TEXT, quality_flags TEXT
        )""")
        batch = []
        for device, co2 in (("esp32_gd525", 620), ("esp32_gd525_02", 920)):
            minutes = 20 if short_second and device == "esp32_gd525_02" else 66
            for m in range(minutes):
                minute = BASE + timedelta(minutes=m)
                for second in range(0, 60, 10):
                    at = minute + timedelta(seconds=second)
                    batch.append(("gd525", device, at.isoformat().replace("+00:00", "Z"),
                                  co2, None if device == "esp32_gd525" else 25.0,
                                  None if device == "esp32_gd525" else 70.0, 1,
                                  json.dumps(["temperature", "humidity"] if device == "esp32_gd525" else []),
                                  "[]"))
        conn.executemany("""INSERT INTO sensor_reading (
           room_id,device_id,received_at,co2_ppm,temp_in_c,hum_in_pct,pir,faults,quality_flags
        ) VALUES (?,?,?,?,?,?,?,?,?)""", batch)


def make_service(tmp_path: Path):
    path = tmp_path / "sample.db"
    make_db(path)
    models = tmp_path / "models"
    for device in ("esp32_gd525", "esp32_gd525_02"):
        make_checkpoint(models, device, "co2_only", bias=0.1)
        make_checkpoint(models, device, "multivariate", bias=0.2)
    return ShadowService(path, models), path


def test_checkpoint_matches_single_t15_and_scaler(tmp_path):
    path = make_checkpoint(tmp_path, "esp32_gd525", "co2_only", bias=0.2)
    model = CheckpointPredictor(path)
    assert model.lookback == 60
    assert model.horizon == 15
    actual = model.predict([{"co2_ppm": 700.0}] * 60)
    assert actual == pytest.approx(600.0, abs=0.0001)
    with pytest.raises(ValueError):
        model.predict([{"co2_ppm": 700.0}] * 59)


def test_separate_devices_fallback_and_horizon(tmp_path):
    service, db = make_service(tmp_path)
    now = BASE + timedelta(minutes=66)
    result = service.run_once(now, write=False)
    assert len(result) == 2
    assert all(row["status"] == "ok" for row in result)
    first = result[0]["prediction"]
    second = result[1]["prediction"]
    assert first["profile"] == "co2_only"  # DHT22 pertama tidak tersedia
    assert second["profile"] == "co2_only"  # RMSE validasi terendah di device 2
    assert first["predicted_co2_ppm"] == pytest.approx(500.0, abs=0.0001)
    assert second["predicted_co2_ppm"] == pytest.approx(500.0, abs=0.0001)
    assert first["origin_ts"] == "2026-11-29T09:05:00Z"
    assert first["target_ts"] == "2026-11-29T09:20:00Z"
    assert second["origin_ts"] == first["origin_ts"]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='ml_gru_prediction'").fetchone()[0] == 0


def test_write_only_shadow_table_idempotent(tmp_path):
    service, db = make_service(tmp_path)
    now = BASE + timedelta(minutes=66)
    service.run_once(now, write=True)
    service.run_once(now, write=True)
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT device_id,profile,origin_ts,target_ts FROM ml_gru_prediction ORDER BY device_id").fetchall()
        assert len(rows) == 2
        assert [r[0] for r in rows] == ["esp32_gd525", "esp32_gd525_02"]
        assert rows[0][1] == "co2_only"
        assert rows[1][1] == "co2_only"
        assert conn.execute("SELECT COUNT(*) FROM sensor_reading").fetchone()[0] == 66 * 6 * 2


def test_stale_device_skipped_but_other_runs(tmp_path):
    service, db = make_service(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM sensor_reading WHERE device_id='esp32_gd525' AND received_at >= '2026-11-29T09:04:00Z'")
    result = service.run_once(BASE + timedelta(minutes=66), write=False)
    assert result[0]["status"] == "no_recent_measured_co2"
    assert result[1]["status"] == "ok"


def test_invalid_checkpoint_rejected(tmp_path):
    path = make_checkpoint(tmp_path, "esp32_gd525", "co2_only", bias=0.2)
    data = torch.load(path, weights_only=True)
    data["architecture"] = "unknown"
    torch.save(data, path)
    with pytest.raises(ValueError, match="bukan GRU-single-t15"):
        CheckpointPredictor(path)


def test_device1_multivariate_priority_when_dht_recovers(tmp_path):
    service, db = make_service(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.execute("""UPDATE sensor_reading
                        SET temp_in_c=25.0, hum_in_pct=70.0, faults='[]'
                        WHERE device_id='esp32_gd525'""")
    result = service.run_once(BASE + timedelta(minutes=66), write=False)
    assert [entry["status"] for entry in result] == ["ok", "ok"]
    assert result[0]["prediction"]["profile"] == "multivariate"
    assert result[0]["prediction"]["predicted_co2_ppm"] == pytest.approx(600.0, abs=0.0001)
    assert result[1]["prediction"]["profile"] == "co2_only"


def test_device2_falls_back_when_co2_only_checkpoint_missing(tmp_path):
    service, db = make_service(tmp_path)
    path = service.models_dir / "esp32_gd525_02" / "models" / "co2_only" / "checkpoint.pt"
    path.unlink()
    # Instansiasi ulang wajib agar model yang hilang tidak tetap ada di cache.
    service = ShadowService(db, service.models_dir)
    result = service.run_once(BASE + timedelta(minutes=66), write=False)
    assert result[1]["status"] == "ok"
    assert result[1]["prediction"]["profile"] == "multivariate"
    assert result[1]["prediction"]["predicted_co2_ppm"] == pytest.approx(600.0, abs=0.0001)
