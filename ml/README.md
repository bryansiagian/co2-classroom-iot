# Machine Learning — Prediksi CO₂ GD 525

Repository ini memuat beberapa generasi pipeline Machine Learning untuk Tugas Akhir. **Pipeline aktif untuk eksperimen GD 525 dua ESP32 adalah `ml/pipeline/`**. Implementasi `ml/preprocessing/` bersama `ml/training/`, serta `ml/src/`, tetap dipertahankan sebagai referensi pengembangan sebelumnya. Jangan mencampur format data, checkpoint, scaler, atau metrik dari pipeline yang berbeda.

## 1. Kontrak eksperimen aktif (`ml/pipeline/`)

- **Perangkat:** `esp32_gd525` dan `esp32_gd525_02`; setiap perangkat diproses dan dilatih secara terpisah.
- **Sumber:** tabel `sensor_reading` pada snapshot SQLite. Acuan waktu `received_at` dalam UTC.
- **Frekuensi:** pembacaan MQTT sekitar 10 detik; agregasi sensor ke grid 1 menit. CO₂, suhu, kelembapan dirata-ratakan; PIR menggunakan nilai maksimum.
- **Profil:** `co2_only` (CO₂) dan `multivariate` (CO₂, suhu, RH, PIR).
- **Kelayakan menit:** parameter pengembangan minimal 5 sampel valid dari ekspektasi 6 sampel per menit.
- **Data hilang:** fitur dapat menggunakan *causal forward-fill* hingga 5 menit **di dalam split**; nilai label CO₂ untuk evaluasi hanya berasal dari pengukuran yang valid. Metode ini berbeda dari interpolasi dua sisi pada pipeline terdahulu.
- **Split:** kronologis 70% train / 15% validation / 15% test, sebelum pengisian fitur. Scaler Min-Max dihitung hanya dari train.
- **Lookback:** kandidat 15, 30, atau 60 menit. **Output GRU satu nilai CO₂ pada t+15 menit**, bukan seluruh t+1 hingga t+15.
- **Eksperimen:** E0 Persistence, E1 GRU CO₂-only, E2 GRU multivariat. Hyperparameter dipilih hanya berdasarkan RMSE validation; evaluasi test menggunakan timestamp target yang sama.
- **Metrik:** MAE, RMSE, R²; klasifikasi pada ambang 800, 1000, dan 1500 ppm, serta metrik peringatan dini ketika terdapat kejadian yang memadai.

> Dataset hasil pengolahan fitur tambahan atau pelengkapan DHT22 harus memiliki catatan asal data dan metode pengolahan yang dapat ditelusuri. Jangan menyamakan perkiraan fitur dengan pengukuran sensor langsung. File mentah, database, checkpoint, dan laporan eksperimen lokal tidak masuk ke Git.

## 2. Struktur folder dan status

```text
ml/
├── pipeline/                         # AKTIF — GD525 dua perangkat
│   ├── prepare.py                    # SQLite snapshot -> menit per perangkat/profil
│   ├── reconstruct_dht_exploratory.py # pelengkapan fitur DHT untuk eksperimen
│   ├── train.py                      # Persistence + GRU, tuning dan checkpoint
│   ├── run_both.py                   # orkestrasi eksperimen kedua ESP32
│   ├── evaluate_ventilation.py       # analisis error, ambang, episode, lead time
│   └── test_*.py                     # unit test pipeline aktif
├── preprocessing/                    # HISTORIS — preprocessing GD525 terdahulu
│   ├── resample_sensor_data.py
│   ├── build_windows.py
│   └── tests/
├── training/                         # HISTORIS — training GD525 terdahulu
│   ├── train_gru.py
│   └── tests/
├── src/                              # LEGACY — pipeline demo/real terdahulu
├── column_map.json                   # pemetaan untuk pipeline ml/src
├── data/processed/                  # keluaran data lokal (tidak untuk commit)
├── models/                          # model lokal (tidak untuk commit)
└── reports/                         # hasil eksperimen lokal (tidak untuk commit)
```

**Catatan kompatibilitas:** `ml/preprocessing/` dan `ml/training/` memakai ketentuan kontinuitas data, pembagian, dan standardisasi yang tidak identik dengan `ml/pipeline/`. Checkpoint lama tidak boleh digunakan sebagai pengganti checkpoint pipeline aktif tanpa penyesuaian dan pengujian. `ml/src/` juga mempunyai kontrak prediksi multi-langkah yang berbeda.

## 3. Jalankan preprocessing dataset aktif

Contoh dari **root repository** menggunakan snapshot database, bukan database aktif H200:

```powershell
python ml/pipeline/prepare.py `
  --db "$HOME\Downloads\co2class_snapshot_20261129_152508.db" `
  --room gd525 `
  --device-id esp32_gd525 `
  --start-utc "2026-11-09T17:00:00Z" `
  --out "ml/data/processed/gd525/esp32_gd525"

python ml/pipeline/prepare.py `
  --db "$HOME\Downloads\co2class_snapshot_20261129_152508.db" `
  --room gd525 `
  --device-id esp32_gd525_02 `
  --start-utc "2026-11-27T13:23:00Z" `
  --out "ml/data/processed/gd525/esp32_gd525_02"
```

Output setiap perangkat adalah `co2_only/minutes.csv`, `multivariate/minutes.csv`, dan `manifest.json`. Contoh snapshot di atas adalah data pengembangan; tanggal awal dan akhir analisis final perlu ditetapkan sesuai catatan penelitian.

## 4. Jalankan training dan evaluasi

Contoh menjalankan tuning pada dua perangkat menggunakan dataset pertama yang sudah disiapkan untuk eksperimen pengembangan:

```powershell
python ml/pipeline/run_both.py `
  --first "ml/data/processed/development/dht_estimated_esp32_gd525" `
  --second "ml/data/processed/gd525/esp32_gd525_02" `
  --out "ml/reports/gd525/dual_device_tuning" `
  --lookbacks 15 30 60 `
  --hidden 32 64 `
  --horizon 15 `
  --epochs 60 `
  --patience 8 `
  --batch 128 `
  --lr 0.001 `
  --min-windows 30 `
  --seed 42 `
  --device cpu
```

Setiap perangkat menghasilkan `results.json`, `trials.csv`, `predictions_test.csv`, dan checkpoint per profil di `models/<profile>/checkpoint.pt` bersama `meta.json`. Ringkasan berada di `dual_results.json` dan `dual_comparison.csv`.

Evaluasi error, klasifikasi ambang, dan episode peringatan:

```powershell
python ml/pipeline/evaluate_ventilation.py `
  --root "ml/reports/gd525/dual_device_tuning" `
  --first "ml/data/processed/development/dht_estimated_esp32_gd525" `
  --second "ml/data/processed/gd525/esp32_gd525_02" `
  --out "ml/reports/gd525/dual_device_evaluation" `
  --thresholds 800 1000 1500 `
  --horizon 15 `
  --change-cutoff 50 `
  --plot-days 2
```

**Interpretasi:** RMSE prediksi dan recall peringatan dini mengukur kemampuan yang berbeda. Jika tidak terdapat crossing pada ambang 1000 ppm, kemampuan peringatan dini pada ambang tersebut belum terukur, bukan otomatis berhasil.

## 5. Inferensi GRU pada backend (ML-06)

Implementasi yang sedang dikembangkan ada pada:

- `backend/backend/app/gru_shadow.py`: membaca checkpoint `GRU-single-t15`, menyiapkan riwayat satu menit dan menghasilkan satu prediksi per perangkat.
- `backend/backend/tools/run_gru_shadow.py`: runner inferensi sekali jalan atau setiap menit.
- `backend/backend/tests/test_gru_shadow.py`: unit test.
- `docs/ml06-gru-shadow-deployment.md`: panduan operasional dan deployment.

Uji lokal dengan snapshot dan checkpoint:

```powershell
python backend/backend/tools/run_gru_shadow.py `
  --db "$HOME\Downloads\co2class_snapshot_20261129_152508.db" `
  --models-dir "ml/reports/gd525/dual_device_tuning" `
  --as-of "2026-11-29T15:24:00Z"
```

Mode default adalah **dry-run**. Kode shadow inference tidak mengubah MQTT, LED, ataupun rekomendasi ventilasi. Parameter `--write` dan `--loop` hanya digunakan setelah deployment dan verifikasi terpisah. Checkpoint per perangkat tidak otomatis menjadi satu model bersama.

## 6. Jalankan pengujian

Dari root repository:

```powershell
python -m unittest discover -s ml/pipeline -p "test_*.py" -v
python -m pytest -q backend/backend/tests/test_gru_shadow.py
```

Pengujian untuk kode preprocessing dan training lama dipertahankan di masing-masing folder `tests/`. Jalankan pengujiannya secara terpisah bila kode historis diubah. Hasil pengujian terhadap dataset baru harus dicatat kembali karena data sensor terus bertambah.

## 7. Dokumentasi dan pengelolaan branch

- [Roadmap pengembangan](../docs/development-roadmap.md)
- [Roadmap dua perangkat](../docs/gd525-ml-two-device-roadmap.md)
- [Audit kualitas data awal](../docs/data_quality_audit.md)
- [Dokumentasi preprocessing lama](../docs/data_preprocessing.md)
- [Panduan integrasi ML-06](../docs/ml06-gru-shadow-deployment.md)

`bryan/data-ml-engineering` berisi implementasi awal yang tetap bernilai sebagai histori dan referensi. `feat/gd525-unified-de-ml` memuat pipeline aktif. Setelah review dan semua pengujian relevan berhasil, branch pengembangan dapat digabung ke `main` melalui pull request; branch lama baru dihapus setelah riwayatnya terbukti tercakup dan tidak ada pekerjaan lain yang masih bergantung padanya.
