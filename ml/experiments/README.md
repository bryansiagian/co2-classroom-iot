# Eksperimen Prediksi CO₂ GD 525

Dokumentasi eksperimen Tugas Akhir mengenai prediksi konsentrasi
CO₂ jangka pendek dan rekomendasi ventilasi proaktif menggunakan GRU.

## Lingkungan eksperimen

- GPU: NVIDIA H200 MIG 1g.18gb (tercatat pada ML-11)
- Framework: PyTorch
- Interval data: 1 menit
- Horizon prediksi: 15 menit
- Pembagian data kronologis: 70/15/15
- Lookback: 15, 30, dan 60 menit
- Random search: 10 kombinasi hiperparameter pada 3 lookback
- Seed pencarian: 42
- Seed evaluasi: 42, 43, 44, 45, 46
- Maksimum epoch: 100
- Early stopping patience: 10

## Struktur direktori

| Direktori | Fungsi |
|---|---|
| random_search | Pencarian hiperparameter GRU |
| multi_seed | Evaluasi menggunakan lima seed |
| features | Evaluasi PIR, multivariat, dan utilitas imputasi |
| transfer | Transfer learning, fine-tuning, dan model gabungan |
| early_warning | Evaluasi peringatan dini dan analisis jadwal |
| visualization | Pembuatan grafik dan matriks evaluasi |
| semhas | Eksperimen utama dan subset seminar hasil |
| results | Ringkasan hasil eksperimen |

## Hasil utama ESP32 pertama

Periode 9 November 2026 pukul 17.58 WIB sampai sebelum
5 Desember 2026 pukul 15.25 WIB.

Jumlah target pengujian: 5.266.

| Model | MAE (ppm) | RMSE (ppm) | R² |
|---|---:|---:|---:|
| E0 Persistence | 25.7480 | 52.7840 | 0.6092 |
| E1 GRU CO₂-only | 26.2979 | 50.4176 | 0.6435 |

Konfigurasi terpilih C07 menggunakan lookback 60 menit,
2 lapisan GRU, 16 hidden units, batch size 32,
learning rate 0.001, dan dropout 0.2.

GRU menghasilkan RMSE lebih rendah dan R² lebih tinggi.
Persistence menghasilkan MAE lebih rendah.

Tidak terdapat target aktual ≥1.000 ppm pada data uji utama.

## Evaluasi subset multivariat

Periode 9 November 2026 pukul 17.58 WIB sampai sebelum
24 November 2026 pukul 00.00 WIB.

Jumlah target pengujian bersama: 2.801.

| Model | MAE (ppm) | RMSE (ppm) | R² |
|---|---:|---:|---:|
| E0 Persistence | 17.5814 | 36.1611 | 0.6881 |
| E1 GRU CO₂-only | 21.1001 | 36.1133 | 0.6887 |
| E2 GRU Multivariat | 19.0488 | 35.1902 | 0.7044 |

E1 menggunakan lookback 30 menit dan E2 menggunakan
lookback 60 menit. Perbedaan hasil mencakup pengaruh
fitur masukan dan konfigurasi model terpilih.

## Indeks hasil eksperimen

| Direktori hasil | Keterangan |
|---|---|
| ml11 | Perbandingan lookback |
| ml12 | Random search |
| ml13 | Evaluasi lima seed |
| ml14a | Evaluasi tambahan PIR |
| ml14b_same | Evaluasi fitur berpasangan |
| ml14b_previous | Evaluasi fitur berpasangan alternatif |
| ml14cde | Transfer, fine-tuning, dan model gabungan |
| ml15a | Distribusi CO₂ dan kejadian ambang |
| ml15bc | Parameter dan evaluasi ambang relatif |
| ml15def | Evaluasi peringatan dini |
| ml16 | Analisis berdasarkan jadwal |
| ml17 | Daftar visualisasi |
| ml17b | Matriks pengujian |
| e01_full | Hasil utama periode penuh |
| e2_subset | Perbandingan subset multivariat |

## Reproduksi eksperimen

Skrip utama tersedia pada:

- semhas/run_e01.py
- semhas/run_subset.py

Eksperimen memerlukan CUDA, PyTorch, NumPy, pandas,
dan snapshot SQLite yang sesuai.

Keluaran eksperimen menggunakan variabel lingkungan
SEMHAS_E01_OUT dan SEMHAS_E2_OUT.

Skrip random search menggunakan BASE, PREV, dan OUT.
Beberapa eksperimen membutuhkan hasil tahap sebelumnya,
riwayat commit Git, dan struktur direktori
~/gd525-experiments/ dari lingkungan penelitian.

Repository menyimpan kode sumber yang tersedia,
konfigurasi, dan ringkasan metrik. Snapshot database,
dataset mentah, checkpoint model, dan prediksi individual
tidak disertakan.

Skrip asli ML-11 serta sebagian tahap ML-15 tidak tersedia
dalam arsip ini. Reproduksi penuh memerlukan artefak tambahan
dari lingkungan penelitian.

## Catatan

Hasil periode bersama merupakan eksperimen pendukung.

Skrip imputasi merupakan utilitas terpisah yang dapat
mengubah database jika opsi penulisan digunakan.
Jangan menjalankannya pada database operasional
tanpa pemeriksaan dan pencadangan.

Penyimpanan skrip eksperimen ini tidak mengubah model
yang digunakan oleh layanan operasional.
