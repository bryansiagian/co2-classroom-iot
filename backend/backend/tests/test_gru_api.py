"""ML-06G: pengujian API GRU (SQLite sintetis, tanpa MQTT dan DB lapangan)."""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.gru_api import history_gru_predictions, latest_gru_predictions  # noqa: E402


class FakeDB:
    def __init__(self, with_table: bool = True):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        if with_table:
            self.conn.executescript("""
                CREATE TABLE ml_gru_prediction (
                    id INTEGER PRIMARY KEY, room_id TEXT, device_id TEXT,
                    origin_ts TEXT, target_ts TEXT, co2_ppm REAL, profile TEXT,
                    model TEXT, checkpoint_sha256 TEXT, lookback_minutes INTEGER,
                    horizon_minutes INTEGER, last_observed_co2_ts TEXT,
                    written_at TEXT
                );
            """)

    def query(self, sql: str, params: tuple = ()):
        return self.conn.execute(sql, params).fetchall()

    def add(self, device: str, origin: str, co2: float, room: str = "gd525"):
        self.conn.execute("""
            INSERT INTO ml_gru_prediction (
                room_id,device_id,origin_ts,target_ts,co2_ppm,profile,model,
                checkpoint_sha256,lookback_minutes,horizon_minutes,
                last_observed_co2_ts,written_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (room, device, origin, origin, co2, "co2_only",
              "GRU-co2_only-t+15", "abc", 60, 15, origin, origin))
        self.conn.commit()


NOW = datetime(2026, 11, 30, 11, 5, tzinfo=timezone.utc)


def test_missing_table_returns_empty_list():
    db = FakeDB(with_table=False)
    assert latest_gru_predictions(db, "gd525", NOW, 180) == []
    assert history_gru_predictions(db, "gd525", "2026-11-30T11:00:00Z",
                                   "2026-11-30T11:05:00Z", None, 100) == []


def test_latest_separates_devices_and_room():
    db = FakeDB()
    db.add("esp32_gd525", "2026-11-30T11:00:00Z", 460)
    db.add("esp32_gd525", "2026-11-30T11:04:00Z", 470)
    db.add("esp32_gd525_02", "2026-11-30T11:04:00Z", 500)
    db.add("other", "2026-11-30T11:05:00Z", 999, room="other_room")
    rows = latest_gru_predictions(db, "gd525", NOW, 180)
    assert [(r["device_id"], r["co2_ppm"]) for r in rows] == [
        ("esp32_gd525", 470), ("esp32_gd525_02", 500)
    ]
    assert all(r["stale"] is False for r in rows)
    assert all(r["last_observed_age_s"] == 60 for r in rows)


def test_stale_indicator_uses_last_observed_timestamp():
    db = FakeDB()
    db.add("esp32_gd525", "2026-11-30T11:01:00Z", 468)
    rows = latest_gru_predictions(db, "gd525", NOW, 180)
    assert len(rows) == 1
    assert rows[0]["last_observed_age_s"] == 240
    assert rows[0]["stale"] is True


def test_history_filters_device_range_limit_and_orders_oldest_first():
    db = FakeDB()
    for n in range(5):
        origin = f"2026-11-30T11:0{n}:00Z"
        db.add("esp32_gd525", origin, 450 + n)
        db.add("esp32_gd525_02", origin, 550 + n)
    rows = history_gru_predictions(db, "gd525", "2026-11-30T11:00:00Z",
                                   "2026-11-30T11:04:00Z", "esp32_gd525", 2)
    assert [r["origin_ts"] for r in rows] == [
        "2026-11-30T11:03:00Z", "2026-11-30T11:04:00Z"
    ]
    assert [r["co2_ppm"] for r in rows] == [453, 454]


def test_reads_do_not_modify_db():
    db = FakeDB()
    db.add("esp32_gd525", "2026-11-30T11:04:00Z", 470)
    before = db.query("SELECT COUNT(*) AS n FROM ml_gru_prediction")[0]["n"]
    latest_gru_predictions(db, "gd525", NOW, 180)
    history_gru_predictions(db, "gd525", "2026-11-30T11:00:00Z",
                            "2026-11-30T11:05:00Z", None, 100)
    after = db.query("SELECT COUNT(*) AS n FROM ml_gru_prediction")[0]["n"]
    assert before == after == 1
