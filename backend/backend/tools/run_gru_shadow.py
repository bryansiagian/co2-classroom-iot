#!/usr/bin/env python3
"""ML-06: jalankan inferensi GRU t+15 (mode observasi tanpa mengirim ke MQTT)."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Mendukung: python backend/backend/tools/run_gru_shadow.py dari root repo.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.gru_shadow import ShadowService, utc  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="SQLite backend yang berisi sensor_reading")
    parser.add_argument("--models-dir", type=Path, required=True,
                        help="Folder induk esp32_gd525/ dan esp32_gd525_02/")
    parser.add_argument("--room", default="gd525")
    parser.add_argument("--devices", nargs="+", default=["esp32_gd525", "esp32_gd525_02"])
    parser.add_argument("--minimum-samples", type=int, default=5)
    parser.add_argument("--max-ffill", type=int, default=5)
    parser.add_argument("--write", action="store_true", help="Simpan ke tabel ml_gru_prediction")
    parser.add_argument("--loop", action="store_true", help="Jalankan tiap menit (default hanya sekali)")
    parser.add_argument("--as-of", type=str, help="Waktu simulasi UTC; hanya untuk sekali jalan")
    args = parser.parse_args()
    if args.as_of and args.loop:
        parser.error("--as-of tidak boleh digabung dengan --loop")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = ShadowService(args.db, args.models_dir, room_id=args.room, devices=tuple(args.devices),
                            minimum_samples=args.minimum_samples, max_ffill=args.max_ffill)
    print("ML-06: mode %s; rekomendasi/LED tidak disentuh" % ("WRITE" if args.write else "DRY-RUN"), flush=True)

    def step(now=None):
        results = service.run_once(now, write=args.write)
        print(json.dumps({"run_at_utc": datetime.now(timezone.utc).isoformat(),
                          "write_enabled": args.write, "results": results},
                         ensure_ascii=False), flush=True)
        return results

    if not args.loop:
        result = step(utc(args.as_of) if args.as_of else None)
        if any(row["status"] == "error" for row in result):
            raise SystemExit(1)
        return
    # Poll menit selesai + beberapa detik; akan tetap memproses satu origin/menit.
    while True:
        now = datetime.now(timezone.utc)
        seconds_until_next = 60.0 - now.second - now.microsecond / 1_000_000 + 3.0
        time.sleep(seconds_until_next)
        step()


if __name__ == "__main__":
    main()
