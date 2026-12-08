"""Menyusun respons JSON untuk GET /api/dashboard."""

from __future__ import annotations

from .config import Settings
from .db import Database
from .predictor import HORIZON, Predictor
from .recommend import recommend, reason_for
from .timeutil import iso_to_ms, ms_to_iso

HISTORY_MINUTES = 360


def _minus_minutes(ms: int, minutes: int) -> str:
    return ms_to_iso(ms - minutes * 60_000)


def _latest_non_null(db: Database, room_id: str, column: str):
    rows = db.query(
        f"SELECT {column} AS v FROM sensor_reading "
        f"WHERE room_id=? AND {column} IS NOT NULL "
        "ORDER BY ts_utc DESC, id DESC LIMIT 1",
        (room_id,),
    )
    return rows[0]["v"] if rows else None


def _history(db: Database, room_id: str) -> tuple[list[dict], str | None]:
    latest = db.query(
        """SELECT ts_utc FROM sensor_reading
           WHERE room_id=? AND co2_ppm IS NOT NULL
             AND quality_flags NOT LIKE '%suspect%'
           ORDER BY ts_utc DESC, id DESC LIMIT 1""",
        (room_id,),
    )
    if not latest:
        return [], None

    end = latest[0]["ts_utc"]
    start = _minus_minutes(iso_to_ms(end), HISTORY_MINUTES)

    rows = db.query(
        """SELECT ts_utc, co2_ppm, device_id FROM sensor_reading
           WHERE room_id=? AND co2_ppm IS NOT NULL
             AND quality_flags NOT LIKE '%suspect%'
             AND ts_utc >= ? AND ts_utc <= ?
           ORDER BY ts_utc ASC, id ASC""",
        (room_id, start, end),
    )
    history = [
        {"t": iso_to_ms(row["ts_utc"]), "co2": row["co2_ppm"]}
        for row in rows
    ]
    source_device_id = rows[-1]["device_id"] if rows else None
    return history, source_device_id


def _stored_forecast(
    db: Database, room_id: str
) -> tuple[list[dict], str] | None:
    head = db.query(
        """SELECT created_at, model FROM prediction
           WHERE room_id=?
           ORDER BY created_at DESC, id DESC LIMIT 1""",
        (room_id,),
    )
    if not head:
        return None

    rows = db.query(
        """SELECT target_ts, co2_ppm FROM prediction
           WHERE room_id=? AND created_at=? AND model=?
           ORDER BY horizon_min""",
        (room_id, head[0]["created_at"], head[0]["model"]),
    )
    if len(rows) != HORIZON:
        return None

    forecast = [
        {"t": iso_to_ms(row["target_ts"]), "co2": round(row["co2_ppm"])}
        for row in rows
    ]
    return forecast, head[0]["model"]


def _events(history: list[dict], s: Settings) -> list[dict]:
    events: list[dict] = []

    def dropping(index: int) -> bool:
        return (
            index >= 3
            and history[index - 3]["co2"] - history[index]["co2"] > 120
        )

    for index in range(1, len(history)):
        previous = history[index - 1]["co2"]
        current = history[index]["co2"]
        timestamp = history[index]["t"]

        if previous < s.th_high <= current:
            threshold = f"{int(s.th_high):,}".replace(",", ".")
            events.append(
                {
                    "t": timestamp,
                    "text": f"CO₂ melewati {threshold} ppm",
                    "level": "high",
                }
            )
        elif previous < s.th_watch <= current:
            events.append(
                {
                    "t": timestamp,
                    "text": f"CO₂ melewati {int(s.th_watch)} ppm",
                    "level": "watch",
                }
            )

        if dropping(index) and not dropping(index - 1):
            events.append(
                {
                    "t": timestamp,
                    "text": "CO₂ turun cepat, ventilasi diduga dibuka",
                    "level": "good",
                }
            )

    return list(reversed(events))[:5]


def _device_readings(db: Database, room_id: str) -> dict:
    readings = {}
    for device_id in ("esp32_gd525", "esp32_gd525_02"):
        rows = db.query(
            """SELECT ts_utc, co2_ppm, temp_in_c, hum_in_pct, pir
               FROM sensor_reading
               WHERE room_id=? AND device_id=?
                 AND COALESCE(quality_flags, '') NOT LIKE '%suspect%'
               ORDER BY ts_utc DESC, id DESC LIMIT 1""",
            (room_id, device_id),
        )
        if rows:
            row = rows[0]
            readings[device_id] = {
                "t": iso_to_ms(row["ts_utc"]),
                "co2": row["co2_ppm"],
                "tempIn": row["temp_in_c"],
                "humIn": row["hum_in_pct"],
                "motion": None if row["pir"] is None else bool(row["pir"]),
            }
    return readings


def build_dashboard(
    db: Database, s: Settings, predictor: Predictor, room_id: str
) -> dict | None:
    history, source_device_id = _history(db, room_id)
    if not history:
        return None
    last = history[-1]

    stored = _stored_forecast(db, room_id)
    if stored:
        forecast, _model = stored
    else:
        values = predictor.predict([float(point["co2"]) for point in history[-60:]])
        forecast = [
            {"t": last["t"] + minute * 60_000, "co2": round(value)}
            for minute, value in enumerate(values, start=1)
        ]

    rec = recommend([float(point["co2"]) for point in forecast], s)

    pir_rows = db.query(
        "SELECT 1 FROM sensor_reading WHERE room_id=? AND pir=1 AND ts_utc > ? LIMIT 1",
        (room_id, _minus_minutes(last["t"], 5)),
    )

    return {
        "room": s.room_label,
        "updatedAt": last["t"],
        "current": {
            "co2": last["co2"],
            "co2DeviceId": source_device_id,
            "tempIn": _latest_non_null(db, room_id, "temp_in_c"),
            "humIn": _latest_non_null(db, room_id, "hum_in_pct"),
            "tempOut": _latest_non_null(db, room_id, "temp_out_c"),
            "humOut": _latest_non_null(db, room_id, "hum_out_pct"),
            "occupied": bool(pir_rows),
        },
        "history": history,
        "forecast": forecast,
        "recommendation": {
            "action": rec.action,
            "minutes": rec.minutes,
            "reason": reason_for(rec.action, rec.peak, rec.at15, s.th_high),
        },
        "deviceReadings": _device_readings(db, room_id),
        "events": _events(history[-360:], s),
    }