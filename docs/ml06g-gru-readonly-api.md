# ML-06G.1 — API baca-saja prediksi GRU

## Tujuan

Memisahkan tampilan prediksi **GRU t+15 per perangkat** dari prediktor aktif
**Persistence** pada API lama. Endpoint GRU hanya menjalankan `SELECT` SQLite.
Tidak mengirim pesan MQTT, mengubah rekomendasi ventilasi, atau mengendalikan LED.

## Endpoint

- `GET /api/gru/latest` — daftar prediksi terakhir per perangkat di ruang backend
  (`settings.room_id`). Jika tabel GRU belum ada, hasil `[]`.
- `GET /api/gru/predictions?from=2026-11-30T11:00:00Z&to=2026-11-30T12:00:00Z`
  — riwayat dibatasi menurut **origin_ts (UTC)**, bukan target_ts.
  Opsional: `device_id=esp32_gd525` dan `limit=500` (1–5000).

Setiap item memiliki `room_id`, `device_id`, `origin_ts`, `target_ts`,
`co2_ppm`, `profile`, `model`, `checkpoint_sha256`, `lookback_minutes`,
`horizon_minutes`, `last_observed_co2_ts`, dan `written_at`.

Endpoint `/api/gru/latest` menambahkan `last_observed_age_s` dan `stale`.
Nilai stale dihitung dari usia pengukuran CO2 terakhir, mengikuti
`settings.stale_after_s`. Status ini **bukan** jaminan akurasi model.
Jika perangkat belum pernah memiliki prediksi, tidak ada item untuk perangkat itu.

## Kompatibilitas

- `/api/predictions`, `/api/dashboard`, `/api/health` tidak berubah.
- `co2-gru-shadow.service` tetap berjalan menggunakan environment `.venv-ml`.
- FastAPI aktif harus di-restart **secara terencana** setelah kode baru di-deploy.
  Restart ini mungkin menyebabkan jeda singkat ingest MQTT; lakukan setelah
  verifikasi, jangan sembarangan menghentikan Mosquitto.
- API hanya membaca tabel `ml_gru_prediction`; tidak membutuhkan PyTorch.
- Untuk frontend, jangan menganggap data `stale=true` sebagai prediksi terkini.
