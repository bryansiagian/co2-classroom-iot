# ML-06 — Deployment GRU t+15 ke H200 (tahap shadow)

## Arsitektur

```text
ESP32 A/B (MQTT -> backend existing -> sensor_reading)
                                  |
               run_gru_shadow.py (proses independen)
                     |            |
            filter device A  filter device B
                     |            |
                1-minute grid, >=5 sampel/menit
                     |            |
                  scaler train-only + GRU (per device)
                                  |
                    ml_gru_prediction (t+15)

MQTT rekomendasi dan LED existing tidak disentuh pada tahap ini.
```

Checkpoint `ml/pipeline/train.py` berisi `state_dict`, `profile`, `lookback`, `horizon`, `hidden`, `layers`, serta scaler MinMax. Seluruh field itu dibaca langsung dari checkpoint saat inferensi. Model yang tersedia pada hasil tuning: masing-masing `co2_only` dan `multivariate` untuk `esp32_gd525` serta `esp32_gd525_02`.

**Kebijakan pemilihan model (RMSE validasi, bukan RMSE test):** `esp32_gd525` memprioritaskan `multivariate` (52,54 ppm dibanding `co2_only` 56,98 ppm), tetapi memakai `co2_only` jika suhu/RH/PIR tidak lengkap atau model multivariat tidak tersedia. `esp32_gd525_02` memprioritaskan `co2_only` (8,27 ppm dibanding `multivariate` 9,84 ppm), dengan `multivariate` sebagai fallback hanya jika model CO₂-only tidak tersedia atau fitur CO₂-only tidak valid dan semua fitur multivariat memenuhi syarat. Prioritas ini ditentukan sebelum menjalankan pengujian operasional, tidak dipilih berdasarkan metrik test. Keputusan ini berlaku pada checkpoint eksperimen saat ini dan perlu dikaji ulang jika model dilatih ulang pada dataset baru.

## Tahap A — Push kode dari Windows

```powershell
cd C:\Users\WIN11\Documents\GitHub\co2-classroom-iot
python -m pytest -q backend/backend/tests/test_gru_shadow.py
git add backend/backend/app/gru_shadow.py backend/backend/tools/run_gru_shadow.py backend/backend/tests/test_gru_shadow.py backend/backend/requirements-ml.txt docs/ml06-gru-shadow-deployment.md
git commit -m "feat(ml): add per-device t+15 GRU shadow service"
git push origin HEAD
```

## Tahap B — Tarik kode dan siapkan PyTorch pada H200

Masuk ke H200:

```powershell
ssh bryan@172.22.44.29
```

Di terminal H200:

```bash
cd ~/co2-classroom-iot
git status --short
git pull --ff-only
python3 -c 'import torch; print(torch.__version__)'
```

Jika PyTorch belum ada, gunakan virtual environment backend yang biasa dipakai server dan instal `torch` versi CPU yang kompatibel; contoh `python3 -m pip install -r backend/backend/requirements-ml.txt` di lingkungan tersebut. Jangan mengubah instalasi sistem Python server sembarangan.

## Tahap C — Kirim checkpoint dari Windows ke H200

Di terminal **PowerShell Windows** (root repo):

```powershell
ssh bryan@172.22.44.29 "mkdir -p ~/co2-classroom-iot/ml/models/gd525/esp32_gd525 ~/co2-classroom-iot/ml/models/gd525/esp32_gd525_02"

scp -r "ml/reports/gd525/dual_device_tuning/esp32_gd525/models" "bryan@172.22.44.29:~/co2-classroom-iot/ml/models/gd525/esp32_gd525/"
scp -r "ml/reports/gd525/dual_device_tuning/esp32_gd525_02/models" "bryan@172.22.44.29:~/co2-classroom-iot/ml/models/gd525/esp32_gd525_02/"
```

Struktur checkpoint pada H200:

```text
ml/models/gd525/
  esp32_gd525/models/co2_only/checkpoint.pt
  esp32_gd525/models/multivariate/checkpoint.pt
  esp32_gd525_02/models/co2_only/checkpoint.pt
  esp32_gd525_02/models/multivariate/checkpoint.pt
```

## Tahap D — Dry-run pada database H200

Di terminal H200:

```bash
cd ~/co2-classroom-iot
python3 backend/backend/tools/run_gru_shadow.py \
  --db backend/backend/data/co2class.db \
  --models-dir ml/models/gd525
```

Periksa hasil `status=ok` dan `prediction.profile` untuk tiap device. Karena script memakai menit lengkap terakhir, model perlu sekurangnya 60 menit data yang memenuhi kriteria dari masing-masing ESP32. Jika data menit terakhir kosong atau tidak lengkap, script menampilkan status tidak tersedia dan **tidak** mengarang prediksi.

## Tahap E — Tulis satu sampel prediksi ke SQLite

Hanya setelah langkah D berhasil:

```bash
python3 backend/backend/tools/run_gru_shadow.py \
  --db backend/backend/data/co2class.db \
  --models-dir ml/models/gd525 \
  --write
```

Periksa tabel:

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect('backend/backend/data/co2class.db') as conn:
    for r in conn.execute('''SELECT device_id, origin_ts, target_ts, profile,
            ROUND(co2_ppm,2) FROM ml_gru_prediction ORDER BY id DESC LIMIT 10'''):
        print(r)
PY
```

## Tahap F — Menjalankan tiap menit (setelah verifikasi)

Untuk uji awal di sesi terminal H200:

```bash
python3 -u backend/backend/tools/run_gru_shadow.py \
  --db backend/backend/data/co2class.db \
  --models-dir ml/models/gd525 \
  --write --loop
```

Hentikan dengan `Ctrl+C`. Setelah pemantauan stabil, barulah daftarkan sebagai service `systemd` terpisah dengan `WorkingDirectory` dan Python virtualenv yang benar, serta hanya **satu instance** aktif agar tidak membuat prediksi duplikat. `ON CONFLICT` melindungi dari insert ganda pada menit yang sama.

## Hal penting

1. Program mengambil data `received_at` UTC, membatasi satu perangkat, mengagregasi setiap menit, memerlukan >=5 sampel per fitur per menit, ffill kausal <=5 menit, mengambil riwayat lookback sesuai checkpoint.
2. Program tidak mengubah tabel lama ataupun kontrak API t+1..t+15. Output langsung t+15 dengan `origin_ts` dan `target_ts` eksplisit.
3. Prediksi E2 pada data yang memiliki kekosongan DHT tidak dilakukan; fallback menggunakan E1 perangkat yang sama. Log profile membuktikannya.
4. Backend MQTT, dashboard dan LED masih menggunakan `PREDICTOR=persistence` / perilaku sebelumnya. Aktivasi rekomendasi GRU membutuhkan kebijakan terpisah dan validasi baru.
5. Snapshot untuk pengujian lokal tidak boleh ditempatkan sebagai database operasional. Hindari overwrite `co2class.db` aktif.
