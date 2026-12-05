# Zudol Scanner (Python CLI)

Alat terminal berbasis Python untuk mencari website judi online di internet (dengan keyword buatan sendiri maupun tanpa keyword), menyimpannya secara langsung satu per satu ke database SQLite lokal, memindai serta memetakan website lain yang terkait, lalu mengekspor seluruh alamat terverifikasi ke file Markdown (`.md`), CSV, dan JSON tanpa duplikat.

Spesifikasi produk tersedia pada [PRD.md](PRD.md) dan konfigurasi bawaan pada [config.json](config.json).

## Cara Kerja Utama

1. Sumber pencarian (`ddg`, `urlscan`, `crtsh`, `feeds`, serta opsi `serpapi` dan `google_cse`) berjalan paralel secara streaming.
2. Begitu 1 alamat ditemukan, alamat tersebut langsung dicatat ke `zudol_scanner.db` (SQLite mode WAL) dengan status `discovered`.
3. Worker pemindai mengambil antrean secara bersamaan, memeriksa konten halaman, rantai redirect, tautan keluar, dan deteksi cloaking, lalu langsung memperbarui baris yang sama di database dengan skor (0 sampai 100), verdict (`confirmed`, `review`, `clean`), jenis keterkaitan (`direct`, `mirror`, `compromised`, `affiliate`), dan bukti indikator.
4. Situs yang diblokir oleh ISP atau gagal dihubungi (`isp_blocked` / `error`) tetap dinilai dari nama domain, jalur URL, serta judul dan snippet pencarian agar situs judi yang sudah diblokir ISP tidak hilang sebagai `clean`.
5. Jika proses dihentikan di tengah jalan dengan `Ctrl+C`, seluruh data yang sudah masuk tetap aman di `zudol_scanner.db`, hasil terverifikasi tetap diekspor ke `.md`, dan sesi berikutnya otomatis melanjutkan antrean `discovered` (`--resume`).

## Instalasi

Membutuhkan Python 3.11 atau lebih baru dan `uv` (atau `pip`).

```bash
uv sync --python 3.12 --extra dev
```

Untuk mengaktifkan opsi rendering JavaScript (`--js`) bagi halaman dinamis:

```bash
uv sync --python 3.12 --extra js
uv run playwright install chromium
```

## Contoh Penggunaan

### 1. Cari, simpan langsung ke database, pindai, dan ekspor ke `.md` (`hunt`)

Mode campuran (`ddg`, `urlscan`, `crtsh`, `feeds`) dengan batas 500 kandidat:

```bash
uv run zudol-scan hunt --mode hybrid --limit 500 --workers 30 --timeout 8 --db zudol_scanner.db --out zudol-list.md
```

Kumpulkan sebanyak-banyaknya tanpa pemotongan batas (`--limit 0`):

```bash
uv run zudol-scan hunt --mode hybrid --limit 0 --workers 40 --timeout 8 --db zudol_scanner.db --out zudol-list.md
```

Mode tanpa keyword kustom (memakai `urlscan`, `crtsh`, `feeds`, dan heuristik struktural):

```bash
uv run zudol-scan hunt --mode keywordless --limit 500 --workers 30 --timeout 8 --db zudol_scanner.db --out zudol-list.md
```

Opsi tambahan yang sering dipakai pada `hunt`:

| Opsi | Fungsi |
|---|---|
| `--limit 0` | Mengambil seluruh hasil dari semua query/pola pada `config.json` tanpa batas pemotongan |
| `--all-feeds` | Menyertakan seluruh domain dari public gambling feeds, bukan hanya yang cocok pola Zudol Indonesia |
| `--depth 2` | Memperdalam penelusuran tautan keluar, link alternatif, dan redirect |
| `--cloaking` | Membandingkan respons User-Agent browser biasa dengan Googlebot dan Referer mesin pencari |
| `--js` | Merender halaman menggunakan Playwright (memerlukan instalasi ekstra `js`) |
| `--rescan` | Memindai ulang URL yang sebelumnya sudah pernah dipindai di database |
| `--no-resume` | Tidak melanjutkan sisa antrean `discovered` dari sesi yang terputus sebelumnya |

### 2. Pantau progres database secara langsung

Karena `zudol_scanner.db` memakai mode WAL, Anda dapat membuka tab terminal kedua sambil `hunt` atau `discover` berjalan untuk memantau jumlah data yang terus masuk:

```bash
uv run zudol-scan stats --db zudol_scanner.db
```

### 3. Cari kandidat saja ke database dan `kandidat.md`, lalu pindai belakangan

```bash
uv run zudol-scan discover --source ddg,urlscan,crtsh,feeds --limit 0 --db zudol_scanner.db --out kandidat.md
uv run zudol-scan scan kandidat.md --mode hybrid --depth 2 --db zudol_scanner.db --out zudol-list.md
```

Memindai daftar domain lokal tanpa keyword:

```bash
uv run zudol-scan scan daftar-domain.md --mode keywordless --cloaking --db zudol_scanner.db --out zudol-list.md
```

### 4. Telusuri website lain yang terkait (`relate`)

```bash
uv run zudol-scan relate contoh-domain.example --pivot links,redirect,ssl,dns,fingerprint --scan-queued --db zudol_scanner.db --out hasil-pivot.md
```

Seluruh domain hasil pivot selalu masuk ke antrean pemindaian terlebih dahulu sebelum masuk ke file koleksi akhir.

### 5. Kelola daftar keyword (`keywords`)

```bash
uv run zudol-scan keywords list
uv run zudol-scan keywords add "pola maxwin" --weight 25
uv run zudol-scan keywords add "bonus\s+new\s+member\s+100%" --regex --weight 20
uv run zudol-scan keywords import keyword-saya.md
uv run zudol-scan keywords export daftar-keyword.md
uv run zudol-scan keywords remove "pola maxwin"
```

### 6. Ekspor ulang dari database lokal (`export`)

```bash
# Markdown tabel (format utama)
uv run zudol-scan export zudol_scanner.db --format md --style table --verdict confirmed,review --out zudol-list.md

# Markdown daftar poin ringkas (domain saja)
uv run zudol-scan export zudol_scanner.db --format md --style list --granularity domain --out zudol-domains.md

# Filter hanya peran tertentu (misal penyedia langsung dan mirror)
uv run zudol-scan export zudol_scanner.db --format md --relationship direct,mirror --out zudol-direct.md

# CSV, JSON, atau format tambahan (hosts, adguard, pihole, aduankonten)
uv run zudol-scan export zudol_scanner.db --format csv --out zudol-results.csv
uv run zudol-scan export zudol_scanner.db --format json --out zudol-results.json
uv run zudol-scan export zudol_scanner.db --format aduankonten --out laporan-komdigi.md
```

Pada format DNS blocklist (`hosts`, `adguard`, `pihole`), hanya domain bertipe `direct` dan `mirror` yang disertakan. Domain bertipe `compromised` (situs sah yang disusupi) tidak dimasukkan ke blocklist full-domain.

## Sumber Pencarian dan API Opsional

Empat sumber utama berjalan tanpa memerlukan API key:

- `ddg`: pencarian multi-mesin via `ddgs` (`duckduckgo`, `brave`, `yahoo`, `startpage`, `mojeek`).
- `urlscan`: pencarian indeks publik `urlscan.io` (opsional `URLSCAN_API_KEY` untuk kuota lebih tinggi).
- `crtsh`: pemantauan Certificate Transparency `crt.sh`.
- `feeds`: daftar domain judi publik komunitas yang dikonfigurasi pada `public_feeds` di [config.json](config.json).

Penyedia pencarian opsional dengan API key:

- `serpapi`: atur variabel lingkungan `SERPAPI_API_KEY` lalu pakai `--source serpapi`.
- `google_cse`: atur `GOOGLE_CSE_API_KEY` dan `GOOGLE_CSE_CX` lalu pakai `--source google_cse`.

## Pengujian

```bash
uv run pytest -v
```
