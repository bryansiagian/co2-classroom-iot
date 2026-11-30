# Roadmap Pengembangan TA CO₂ GD 525 — Data Engineering dan Machine Learning

**Revisi rencana:** 29 November 2026. Status di bawah memisahkan bukti lapangan, kode yang telah ada di GitHub, dan implementasi patch yang belum diterapkan. Perubahan ini tidak mengklaim hasil eksperimen yang belum diuji.

## Kontrak penelitian yang disepakati

- Perangkat: `esp32_gd525` dan `esp32_gd525_02`; **jangan campur rata-rata dua sensor** sebelum dilakukan pengujian kesesuaian/kalibrasi.
- Ruangan: GD 525. Perangkat pertama terpasang 9 November 2026; kedua terpasang 27 November 2026. Tanggal/jam awal data penelitian ditetapkan dari catatan pemasangan dan stabilisasi (bukan dari record paling awal).
- Raw data disimpan oleh backend dalam SQLite; model membaca **snapshot read-only**. Timestamp acuan `received_at` UTC.
- MQTT sekitar 10 detik per pesan; data model berinterval 1 menit; agregasi CO₂/suhu/RH = mean, PIR = max.
- Profil: `co2_only` dan `multivariate` (CO₂, suhu, kelembapan, PIR) dibuat **per device**.
- Minimal 5 dari 6 pengamatan valid per menit (parameter pengembangan, bukan standar sensor).
- Split kronologis **70/15/15 sebelum pengisian**. Pengisian fitur hilang terbatas 5 menit menggunakan **forward-fill kausal** per split dan per device. **Label CO₂ tidak pernah diisi**.
- Target utama hanya satu keluaran: **CO₂ pada t+15 menit**; lookback 15, 30, 60 menit.
- Normalisasi Min-Max di-fit pada train saja. Val untuk memilih model, test hanya untuk pelaporan akhir.
- E0 persistence, E1 GRU univariat, E2 GRU multivariat. Evaluasi pada timestamp target yang identik: MAE, RMSE, R².
- Rekomendasi dinilai pada threshold utama 1000 ppm, sensitivitas 800 dan 1500 ppm; lead time episode membutuhkan kejadian positif nyata.

## Milestone A — Kestabilan IoT dan akuisisi

- [x] Dua ESP32 mengirim data ke MQTT Mosquitto H200 dan SQLite; telah diamati 359 record/perangkat dalam satu jam (27 Nov 2026).
- [x] Identitas perangkat terpisah dalam data.
- [ ] Perbaiki DHT22 perangkat pertama; perangkat kedua tercatat berfungsi saat pengujian.
- [ ] Uji kesesuaian dua MH-Z19C karena selisih rata-rata CO₂ pada ruang kosong sekitar 164 ppm dalam pengamatan 15 menit.
- [ ] Lengkapi catatan pemasangan, stabilisasi, downtime, dan backup off-server.
- [ ] Selesaikan pengumpulan data resmi >= 4 minggu.

## Milestone B / DE — Dataset nyata dan kualitas data

- [x] Audit dan resampling development tersedia pada `ml/preprocessing/` di branch data engineering.
- [x] Pembentukan window dan dua profil sudah tersedia dalam kode pengembangan.
- [ ] **DE-08** Terapkan satu pipeline resmi terpisah per device, dengan filter awal instalasi dan snapshot read-only.
- [ ] **DE-09** Terapkan split 70/15/15 dan causal-fill <=5 menit pada fitur tanpa mengubah label CO₂.
- [ ] **DE-10** Jalankan pengujian, audit provenance dan hasil akhir untuk kedua device. Bukukan tabel missing values dan grafik.
- [ ] **DE-11** Bekukan dataset eksperimen akhir beserta batas tanggal, versi kode, dan checksum.

## Milestone C / ML — GRU t+15

- [x] E0 dan implementasi GRU telah tersedia di repo (berbeda antar dua pipeline).
- [ ] **ML-04** Tetapkan satu kontrak E0/E1/E2: tepat t+15, input fitur dan scaler train-only.
- [ ] **ML-05** Jalankan eksperimen lookback 15/30/60 dan variasi hyperparameter, gunakan validation RMSE untuk pemilihan.
- [ ] **ML-06** Jalankan evaluasi akhir pada timestamp test identik: MAE, RMSE, R², grafik aktual vs prediksi.
- [ ] **ML-07** Evaluasi threshold 800/1000/1500, precision/recall/F1 dan lead time dengan mempertimbangkan ketercukupan episode.
- [ ] **ML-08** Lakukan pengulangan seed dan dokumentasikan stabilitas hasil; jangan mengklaim LSTM jika tidak dieksperimenkan.

## Milestone D — Integrasi dan rekomendasi

- [ ] Muat GRU terpilih dan scaler yang sama ke backend (saat ini `GRUPredictor` placeholder); **jangan** deploy output eksperimen development sebagai hasil akhir.
- [ ] Pastikan inference hanya memakai data lampau, grid 1 menit, tidak mengambil data masa depan.
- [ ] Uji end-to-end sensor -> MQTT -> SQLite -> GRU -> rekomendasi -> dashboard/LED, termasuk stale/sensor fault.

## Milestone E — Dokumentasi dan serah-terima

- [ ] Isi Bab IV dengan foto fisik, data hasil audit, tabel eksperimen, grafik, dan batasan yang benar-benar diamati.
- [ ] Sinkronkan rumusan Bab III: forward-fill kausal untuk fitur (bukan interpolasi dua arah), target t+15, dan scaler Min-Max.
- [ ] Lakukan code review, test unit, pemeriksaan .gitignore, dan PR dari branch ML menuju `main`.

## Strategi branch

1. Buat branch baru `feat/gd525-unified-de-ml` **dari `main` terbaru**; jangan force-merge branch yang telah divergen.
2. **Canonical experiment path yang diusulkan:** `ml/pipeline/prepare.py` -> `ml/pipeline/train.py`.
3. Pertahankan `bryan/data-ml-engineering` sebagai arsip implementasi/test lama; cherry-pick commit terpilih hanya setelah perbandingan kode, jangan buang pekerjaan teman.
4. File lama `ml/src/*` dan `ml/training/*` jangan dihapus terlebih dahulu; dokumentasikan sebagai pipeline legacy/development. Setelah verifikasi selesai barulah deprecate melalui PR terpisah.
5. Semua data sensor dan model hasil pelatihan disimpan di direktori yang di-ignore Git, bukan di repository publik.

## Verifikasi penerimaan

- `python -m unittest discover -s ml/pipeline -p 'test_*.py' -v` lulus.
- Per-device report tidak mencampur nilai dua sensor.
- Tidak ada label CO₂ sintetis; gap >5 menit tidak terisi.
- Batas split identik pada kedua profil; model dipilih dari validation.
- Tabel E0/E1/E2 memiliki timestamp target test sama dan horizon tepat 15 menit.
- Hasil riil minimal empat minggu dan pengujian integrasi direkam sebelum status TA dinyatakan final.
