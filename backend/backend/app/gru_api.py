"""API data GRU shadow (baca-saja, tidak mengubah prediksi MQTT/LED)."""
from __future__ import annotations

from datetime import datetime, timezone

from .db import Database
from .timeutil import parse_iso

_COLUMNS = """p.room_id, p.device_id, p.origin_ts, p.target_ts, p.co2_ppm,
              p.profile, p.model, p.checkpoint_sha256, p.lookback_minutes,
              p.horizon_minutes, p.last_observed_co2_ts, p.written_at"""


def _table_exists(db: Database) -> bool:
    """Tampilkan [] jika shadow writer belum membuat tabelnya."""
    return bool(db.query(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ml_gru_prediction' LIMIT 1"
    ))


def latest_gru_predictions(db: Database, room_id: str,
                           now: datetime, stale_after_s: int) -> list[dict]:
    """Satu prediksi paling baru per perangkat dalam satu ruang."""
    if not _table_exists(db):
        return []
    rows = db.query(
        f"""SELECT {_COLUMNS}
            FROM ml_gru_prediction AS p
            JOIN (
                SELECT device_id, MAX(origin_ts) AS origin_ts
                FROM ml_gru_prediction
                WHERE room_id=?
                GROUP BY device_id
            ) AS recent
              ON recent.device_id=p.device_id AND recent.origin_ts=p.origin_ts
            WHERE p.room_id=?
            ORDER BY p.device_id""",
        (room_id, room_id),
    )
    utc_now = now.astimezone(timezone.utc)
    response = []
    for row in rows:
        item = dict(row)
        age_seconds = max(0, int((utc_now - parse_iso(item["last_observed_co2_ts"])).total_seconds()))
        item["last_observed_age_s"] = age_seconds
        item["stale"] = age_seconds > stale_after_s
        response.append(item)
    return response


def history_gru_predictions(db: Database, room_id: str, start: str, end: str,
                            device_id: str | None, limit: int) -> list[dict]:
    """Rentang origin_ts UTC; ambil N data terbaru lalu urutkan kronologis."""
    if not _table_exists(db):
        return []
    clauses = ["p.room_id=?", "p.origin_ts>=?", "p.origin_ts<=?"]
    params: list[str | int] = [room_id, start, end]
    if device_id:
        clauses.append("p.device_id=?")
        params.append(device_id)
    params.append(limit)
    where = " AND ".join(clauses)
    rows = db.query(
        f"""SELECT {_COLUMNS}
            FROM ml_gru_prediction AS p
            WHERE {where}
            ORDER BY p.origin_ts DESC, p.id DESC
            LIMIT ?""",
        tuple(params),
    )
    return [dict(row) for row in reversed(rows)]
