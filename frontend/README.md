# Frontend: Dashboard CO₂ Ruang Kelas

Dashboard Next.js untuk menampilkan CO₂ terukur, prediksi 15 menit (GRU), dan rekomendasi ventilasi.

## Menjalankan

```bash
npm install
cp .env.local.example .env.local   # kosongkan NEXT_PUBLIC_API_URL untuk data simulasi
npm run dev                        # http://localhost:3000
```

## Struktur

- `app/` halaman dan layout
- `components/` Gauge, RecommendationCard, StatTile, CO2Chart, EventList, Dashboard
- `lib/types.ts` kontrak data antara backend dan frontend
- `lib/api.ts` data simulasi atau `GET {NEXT_PUBLIC_API_URL}/api/dashboard`
- `lib/mock.ts` generator data simulasi (hapus setelah backend siap)

## Menyambungkan ke backend

Backend cukup menyediakan `GET /api/dashboard` yang mengembalikan JSON bertipe `Dashboard` (lihat `lib/types.ts`)
dan mengaktifkan CORS untuk `http://localhost:3000`.
## Prediksi GRU shadow (ML-06G)

- `GET /api/dashboard` tetap sumber data operasional dan rekomendasi (saat ini: Persistence).
- `GET /api/gru/latest` menyediakan satu prediksi GRU t+15 terbaru untuk masing-masing ESP32, termasuk status `stale`.
- `GET /api/gru/predictions?from=...&to=...` menyediakan riwayat prediksi GRU. Grafik GRU menggunakan **waktu target** dan tidak boleh dibaca sebagai konsentrasi aktual atau 15 prediksi per menit.
- UI mengambil kedua endpoint GRU tiap 60 detik; kegagalan endpoint GRU tidak menghentikan pemantauan operasional.
- Mode mock tidak mengarang hasil GRU; bagian GRU akan menampilkan status tidak tersedia.

### Uji frontend Windows dengan backend di H200

Backend H200 bind ke `127.0.0.1:8000`, sehingga dari PowerShell Windows buka **terminal SSH terpisah** dan biarkan tetap aktif:

```powershell
ssh -N -L 8000:127.0.0.1:8000 bryan@172.22.44.29
```

Di PowerShell Windows lain, dari folder `frontend`, set alamat API hanya untuk proses pengembangan ini:

```powershell
$env:NEXT_PUBLIC_API_URL = 'http://127.0.0.1:8000'
npm ci
npm run dev
```

Kunjungi `http://localhost:3000`. API mengizinkan origin pengembangan default `http://localhost:3000`. Jangan gunakan URL H200 loopback tanpa port forwarding atau menjalankan backend kedua.

**Catatan:** `NEXT_PUBLIC_API_URL` adalah konfigurasi browser saat build/dev; untuk deployment publik gunakan akses API yang aman dan CORS sesuai host frontend. Mengubah variabel tersebut memerlukan restart `next dev`.
