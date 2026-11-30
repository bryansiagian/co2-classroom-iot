# GD525 — Rekonstruksi DHT22 untuk eksperimen eksploratif

Kode ini membuat **salinan turunan** dataset satu menit yang kompatibel dengan `ml/pipeline/train.py`.

- Sumber: `ml/data/processed/gd525/esp32_gd525/` hasil `prepare.py`.
- Output: `ml/data/processed/development/dht_estimated_esp32_gd525/`.
- Estimasi hanya memakai nilai DHT22 **terukur** dari **TRAIN** untuk membangun median per jam waktu UTC; transisi antarjam diperhalus secara linear.
- Pengisian pendek yang sudah ada di output `prepare.py` tetap dipertahankan.
- Nilai CO2, label t+15, timestamp, dan split tidak diubah.
- Nilai pengganti ditandai di `temp_source`, `hum_source`, `estimated_dht` dan `manifest.json`.
- Kode ini **tidak mengembalikan pengukuran yang hilang** dan tidak boleh dipakai untuk mengklaim DHT22 membaca nilai tersebut. Eksperimen boleh dibandingkan sebagai analisis sensitivitas terhadap input estimasi.

## Instalasi (PowerShell pada root repo)

Ekstrak folder `ml/pipeline/` ke repository, lalu jalankan:

```powershell
python -m unittest discover -s ml/pipeline -p "test_reconstruct_dht_exploratory.py" -v

python ml/pipeline/reconstruct_dht_exploratory.py `
  --input-dir "ml/data/processed/gd525/esp32_gd525" `
  --out-dir "ml/data/processed/development/dht_estimated_esp32_gd525" `
  --min-hour-samples 30

Get-Content "ml/data/processed/development/dht_estimated_esp32_gd525/manifest.json"
```

## Penggunaan opsional dalam eksperimen sensitivitas

**Hanya untuk eksplorasi dan sensitivitas, bukan hasil observasi DHT22 untuk laporan TA.**

```powershell
python ml/pipeline/train.py `
  --input-dir "ml/data/processed/development/dht_estimated_esp32_gd525" `
  --out "ml/reports/gd525/esp32_gd525_dht_estimated_exploration" `
  --lookbacks 15 --hidden 32 --horizon 15 --epochs 2 --min-windows 10 --device cpu
```

Untuk hasil penelitian menggunakan fitur DHT22 **terukur**, utamakan ESP32 kedua yang telah memberikan 3.000 menit valid pada snapshot 29 Nov 2026. Untuk ESP32 pertama tanpa estimasi suhu/RH gunakan model `co2_only`. Jangan menghapus/mengaburkan kolom asal nilai atau menyatakan estimasi sebagai pengukuran sensor.
