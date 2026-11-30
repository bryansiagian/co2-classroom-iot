# Roadmap Data Engineering dan Machine Learning — GD 525

**Status diperbarui:** 30 November 2026. Laporan di bawah adalah bukti tahapan development, belum hasil final empat minggu.

## Data Engineering

| ID | Aktivitas | Status | Bukti |
|---|---|---|---|
| DE-01 | Penerimaan data IoT dari dua ESP32 | Berjalan | MQTT → backend → SQLite H200; kedua device aktif di GD525 |
| DE-02 | Audit awal kualitas data | Selesai untuk snapshot | Audit timestamp, kelengkapan, fault, dan jeda |
| DE-03 | Unit test pipeline | Selesai | Test Windows lulus (sebelumnya 3/3); test evaluasi tambahan tersedia |
| DE-04 | Snapshot SQLite H200 | Selesai | `co2class_snapshot_20261129_152508.db` |
| DE-05 | Preprocessing per-device dan profil | Selesai untuk snapshot | 28.705 menit (`esp32_gd525`), 3.002 menit (`esp32_gd525_02`) |
| DE-06 | Validasi sliding window | Selesai | 15/30/60 menit; target test bersama untuk tiap eksperimen |
| DE-07 | Pelengkapan DHT22 perangkat pertama | Selesai untuk eksplorasi | 8.442 menit historical estimate; sumber data disimpan terpisah |
| DE-08 | Audit dan pembekuan dataset >=4 minggu | Belum | Perlu periode pengumpulan resmi, metadata pemasangan, dan validasi akhir |

## Machine Learning

| ID | Aktivitas | Status | Bukti |
|---|---|---|---|
| ML-01 | Smoke test E0 Persistence, E1 GRU univariat, E2 GRU multivariat | Selesai | 421 target sama di ESP32 kedua |
| ML-02 | Eksperimen pengembangan pada dua perangkat | Selesai | `dual_device_initial/dual_results.json` |
| ML-03 | Tuning model (15/30/60 × 32/64 × 2 profil × 2 device) | **Selesai** | 24/24 riwayat dan `dual_device_tuning/dual_results.json` |
| ML-04 | Analisis kesalahan, kurva aktual-vs-prediksi, kondisi rise/fall | **Kode dan test tersedia, menunggu eksekusi data nyata** | `evaluate_ventilation.py` → grafik dan `errors_by_dynamics.csv` |
| ML-05 | Threshold 800/1000/1500, confusion matrix, event recall, lead time | **Kode dan test tersedia, menunggu eksekusi data nyata** | `evaluate_ventilation.py` → `threshold_classification.csv`, `event_metrics.csv` |
| ML-06 | Integrasi checkpoint terpilih ke backend & dashboard | Belum | Verifikasi inference riil, status stale, dan output rekomendasi |
| ML-07 | Pengujian LED dan sistem terintegrasi | Belum | MQTT rekomendasi dan pengujian end-to-end |
| ML-08 | Evaluasi ulang dataset resmi >=4 minggu & Bab IV | Belum | Pengumpulan kelas, event crossing, hasil metrik final, grafik |

## Hasil tuning development (30 November 2026)

| Device | E0 RMSE test | E1 RMSE test | E2 RMSE test | Target test bersama |
|---|---:|---:|---:|---:|
| `esp32_gd525` | 32,16 ppm | 31,03 ppm | **29,06 ppm** | 4.231 |
| `esp32_gd525_02` | **12,02 ppm** | 17,13 ppm | 14,45 ppm | 376 |

Semua konfigurasi GRU terpilih memiliki lookback 60 menit. Pemilihan menggunakan RMSE **validasi**, bukan test. Pada perangkat pertama, RMSE GRU multivariat lebih rendah daripada persistence, tetapi MAE persistence masih lebih rendah. Pada perangkat kedua persistence unggul dalam seluruh metrik tersebut.

## Aturan kelanjutan

1. Jangan menjalankan ulang training hanya untuk membuat grafik atau confusion matrix; pakai `predictions_test.csv`.
2. Episode CO₂ >=1000 ppm pada data uji harus ditemukan terlebih dahulu. Bila tidak ada kejadian yang memenuhi syarat, laporkan `n=0` atau metrik `null`, bukan keberhasilan palsu.
3. Waktu peringatan = waktu target prediksi dikurangi horizon 15 menit; jangan mengukur lead time dari waktu target.
4. Eval E0/E1/E2 menggunakan target yang sama **di dalam device**. Evaluasi dua perangkat tetap terpisah.
5. Asal nilai dari pengisian historis DHT22 perangkat pertama tetap dicatat untuk reproduksibilitas. Nilai CO₂ target tetap terukur asli.
6. Data pertama sebelum pemasangan GD525 dan data kedua saat sesi pemasangan perlu dipisahkan dengan cutoff yang disepakati serta ditinjau lagi untuk eksperimen final.
