# Product Requirements Document (PRD): Judol Scanner

Status: Draft v2.2 (Format Output Utama Markdown `.md`)
Tanggal: 5 Desember 2026
Target implementasi: Script Python CLI atau Browser Extension Manifest V3 (ditentukan pada tahap implementasi)

## 1. Ringkasan dan Tujuan Inti

Judol Scanner adalah aplikasi untuk mencari website judi online di internet, memindai serta memverifikasi indikasi judi online (baik memakai keyword buatan pengguna maupun tanpa keyword), menelusuri website lain yang terhubung, lalu mengumpulkan seluruh alamat website hasil temuan ke dalam file yang rapi dan bebas duplikat.

Tidak ada alat yang bisa menjamin menemukan 100% seluruh situs judi online di internet karena domain baru terus bermunculan, operator memakai banyak mirror, dan sebagian situs menerapkan cloaking. Sasaran aplikasi ini adalah memperoleh cakupan temuan seluas mungkin dengan tingkat ketepatan (precision) tinggi agar file hasil koleksi tidak tercampur situs normal seperti portal berita atau situs bank.

### Tujuan Produk

1. Mencari kandidat website judi online dari berbagai sumber, baik menggunakan daftar keyword yang dikonfigurasi pengguna maupun tanpa keyword kustom.
2. Memindai setiap kandidat untuk menilai apakah situs tersebut benar terkait judi online beserta daftar bukti yang dapat diperiksa ulang.
3. Menelusuri website lain yang terkait (domain mirror, link alternatif, halaman yang disusupi, dan jaringan infrastruktur bersama) agar koleksi alamat terus bertambah dari satu temuan ke temuan lain.
4. Mengumpulkan, menormalisasi, dan menduplikasi-bersihkan (deduplikasi) alamat website judi online yang ditemukan ke dalam file Markdown (`.md`) sebagai format utama, dengan opsi ekspor `.csv` dan `.json`, serta pemisahan jelas antara temuan kuat dan kandidat yang perlu dicek manual.

### Non-Tujuan (Batasan Eksplisit)

- Tidak mendaftar akun, login, melakukan deposit, atau berinteraksi dengan formulir situs judi.
- Tidak menyerang, memindai celah keamanan, atau mengubah isi situs target maupun situs yang diretas.
- Tidak mengakali CAPTCHA, sistem anti-bot, atau proteksi WAF secara otomatis.
- Tidak mengumpulkan data pribadi pengunjung situs target dan tidak mengirim data ke server pihak ketiga tanpa izin pengguna.

## 2. Arsitektur Dual-Target

Bentuk aplikasi akhir dapat dibangun sebagai Script Python di terminal ataupun Browser Extension sesuai perintah implementasi nanti. Untuk itu, logika inti dipisahkan dari lapisan eksekusi sehingga aturan pencarian, pemindaian, konfigurasi keyword, dan format file output tetap identik di kedua target. Jika pengguna sudah memiliki script dasar atau file daftar keyword lama (misal `keyword-judi-online.md`), keduanya dapat diimpor melalui skema konfigurasi bersama.

```text
+---------------------------------------------------------------------------+
|                      LAPISAN EKSEKUSI (PILIH TARGET)                      |
|  Target A: Python CLI (Terminal)    |  Target B: Browser Extension (MV3)  |
+-------------------------------------+-------------------------------------+
                                      |
                                      v
+---------------------------------------------------------------------------+
|                         LOGIKA INTI (SHARED SPEC)                         |
|  1. Modul Discovery (berbasis keyword dan tanpa keyword)                  |
|  2. Modul Scanner (HTTP/DOM, redirect, link alternatif, cloaking)         |
|  3. Mesin Skoring dan Klasifikasi Keterkaitan                             |
|  4. Kolektor File (normalisasi, deduplikasi, merge, ekspor MD/CSV/JSON)   |
+---------------------------------------------------------------------------+
```

### Perbandingan Target Implementasi

| Aspek | Target A: Script Python CLI | Target B: Browser Extension (Manifest V3) |
|---|---|---|
| Cara pakai utama | Perintah terminal untuk pencarian dan pengumpulan massal, bisa dijadwalkan rutin (cron) | Berjalan di browser saat berselancar, mengumpulkan situs dari tab aktif, hasil pencarian (SERP), dan antrean ringan |
| Akses jaringan | Bebas CORS; dapat mengikuti redirect mentah, memeriksa DNS, sertifikat SSL, dan uji cloaking lintas User-Agent/Referer | Terbatas izin host browser; pemeriksaan DNS, CT log, atau WHOIS membutuhkan API eksternal |
| Halaman berbasis JavaScript | Memakai browser headless opsional (Playwright) saat dibutuhkan | Membaca DOM yang sudah dirender browser pengguna secara langsung |
| Skala pengumpulan | Ratusan hingga ribuan alamat per sesi sesuai rate limit | Puluhan halaman per sesi atau pengumpulan sambil menjelajah |
| Antarmuka | Perintah dan ringkasan di terminal, langsung menulis ke file lokal | Popup ringkas, Side Panel daftar alamat terkumpul, dan halaman Options dengan tombol unduh file |

## 3. Mode Pencarian dan Pemindaian

### 3.1. Mode Berbasis Keyword (`keyword` dan `hybrid`)

Pengguna dapat menambah, mengubah, menghapus, mengaktifkan/menonaktifkan, mengimpor, dan mengekspor daftar keyword sendiri tanpa mengubah kode program. Pada CLI, daftar dikelola melalui file `config.json` (atau YAML) dan perintah terminal; pada Extension, dikelola melalui halaman Options dengan format JSON yang sama.

| Komponen Konfigurasi | Fungsi | Contoh |
|---|---|---|
| Query pencarian (`discovery_queries`) | Kata kunci dan operator pencarian untuk mencari alamat kandidat di mesin pencari | `site:.ac.id "slot gacor"`, `link alternatif togel` |
| Keyword deteksi konten (`keywords`) | Kata kunci berbobot yang dicocokkan pada domain, URL, judul, meta tag, isi teks, dan teks tautan | `link alternatif` (bobot 20), `rtp live slot` (bobot 25) |
| Normalisasi teks dan regex | Menangkap penulisan tersamar seperti leetspeak, karakter homoglyph Unicode, tanda baca sisipan, dan pola regex | `s.l.o.t`, `g4c0r`, `deposit\s+(pulsa|qris|dana)` |
| Whitelist dan konteks negatif | Mengecualikan domain resmi dan menahan skor halaman berita atau edukasi yang sekadar membahas isu judi online | Domain `komdigi.go.id`, frasa `satgas judi online` |

### 3.2. Mode Tanpa Keyword (`keywordless`)

Mode ini bekerja ketika pengguna tidak mengisi keyword kustom sama sekali atau memilih mode `keywordless`.

#### Mencari Alamat Kandidat Tanpa Keyword Kustom

1. Ekspansi tautan dari seed atau hasil temuan. Pengguna memberi satu atau lebih URL awal, atau mengimpor daftar publik/komunitas. Aplikasi menelusuri tautan keluar, tombol login/daftar/link alternatif, tautan AMP (`rel="amphtml"`), dan rantai redirect untuk menemukan alamat situs judi baru.
2. Pemindaian daftar domain mentah. Pengguna memasukkan file berisi daftar domain biasa (misal daftar domain kampus, instansi, atau sitemap) untuk menemukan halaman atau tautan judi yang menyusup tanpa harus menentukan keyword lebih dulu.
3. Pengumpulan pasif dari browser (khusus Extension). Saat pengguna membuka halaman web atau halaman hasil mesin pencari, extension memindai DOM dan daftar tautan yang tampil lalu mengumpulkan alamat yang terindikasi judi ke dalam daftar.
4. Pemantauan domain baru dan pivot jaringan (khusus CLI, atau via API pada Extension). Aplikasi memantau Certificate Transparency log (`crt.sh` atau CertStream), daftar newly registered domains (NRD), serta mencari domain lain yang berbagi IP, ASN, nameserver, sertifikat SAN, atau sidik jari halaman dengan situs judi yang sudah ditemukan.

#### Mengenali Situs Judi Tanpa Keyword Kustom

Mesin deteksi menggabungkan lima sinyal struktural dan perilaku halaman:

1. Pola antarmuka transaksi dan permainan, seperti kombinasi tombol daftar/login berdekatan dengan daftar bank lokal, dompet digital, atau QRIS, banner bonus deposit, widget RTP/jackpot, dan iframe penyedia permainan eksternal.
2. Pola redirect lintas domain dan cloaking, seperti pengalihan langsung lewat HTTP 301/302, `<meta http-equiv="refresh">`, atau JavaScript, serta perbedaan konten saat diakses dengan User-Agent browser biasa, User-Agent crawler, dan Referer mesin pencari.
3. Pola jalur URL, halaman AMP lintas domain, dan kontak layanan (WhatsApp, Telegram, atau ID livechat) yang dipakai berulang di banyak domain berbeda.
4. Sidik jari struktur halaman, meliputi hash favicon, hash template HTML, dan ID analitik atau widget obrolan yang dipakai bersama antar situs judi.
5. Kamus indikator bawaan (baseline signature) yang terpisah dari daftar keyword kustom pengguna. Lapisan ini aktif secara bawaan pada mode `keywordless` dan bisa dimatikan jika pengguna hanya ingin memakai sinyal struktural murni.

## 4. Pemetaan Keterkaitan Website dan Penilaian Risiko

### 4.1. Kategori Keterkaitan Website

Setiap alamat yang ditemukan diberi label peran agar pengguna dapat memilih jenis situs mana saja yang ingin dimasukkan ke file daftar utama:

| Jenis Keterkaitan | Kode | Kriteria Utama | Perlakuan pada File Koleksi Utama |
|---|---|---|---|
| Penyedia langsung | `direct` | Domain utama menyediakan halaman pendaftaran, login, permainan, atau transaksi judi online | Masuk file utama secara otomatis jika lolos skor `confirmed` |
| Domain cermin / alternatif | `mirror` | Domain berbeda yang melakukan redirect langsung ke situs `direct` atau menyajikan kloningan layanan yang sama | Masuk file utama secara otomatis jika lolos skor `confirmed` |
| Situs sah yang disusupi | `compromised` | Domain non-judi (kampus, instansi, sekolah, blog, toko) yang sebagian halaman, subdomain, atau versi AMP-nya disusupi konten/redirect judi | Dipisahkan penandaannya (dan disimpan pada level URL halaman terinjeksi, bukan mencampur domain utama situs sah dengan penyedia judol) |
| Situs afiliasi / promosi | `affiliate` | Halaman artikel, direktori, atau landing page yang memasang tautan rujukan, banner, atau skrip redirect menuju situs judi | Masuk daftar `review` atau file terpisah sesuai filter ekspor pengguna |
| Infrastruktur bersama | `shared_infra` | Domain lain yang ditemukan lewat pivot IP, ASN, nameserver, sertifikat SSL, atau sidik jari halaman | Selalu masuk antrean pemindaian dulu, tidak pernah langsung masuk file hasil sebelum lolos scan |

### 4.2. Skoring dan Pemisahan File Hasil

Skor risiko dihitung dari 0 sampai 100. Seluruh bobot dan ambang batas dapat diatur lewat `config.json`. Nilai awal berikut wajib dikalibrasi ulang memakai sampel situs judi asli dan situs berita/netral pada pengujian Fase 1:

- Skor 0 sampai 29 (`clean`): tidak cukup indikasi judi online, diabaikan dari file koleksi.
- Skor 30 sampai 59 (`review`): ditemukan sebagian indikator, dipisahkan ke daftar `review` untuk dicek manual oleh pengguna agar tidak mengotori file utama.
- Skor 60 sampai 100 (`confirmed`): ditemukan kombinasi kuat indikator konten, struktur pendaftaran/transaksi, atau redirect langsung ke layanan judi, masuk ke file koleksi utama.

Untuk menekan salah deteksi pada situs berita, bank, atau edukasi, kemunculan satu atau dua keyword umum tanpa sinyal struktur atau redirect dibatasi kontribusi skornya agar tidak langsung masuk kategori `confirmed`. Setiap alamat yang tersimpan menyertakan daftar bukti (`evidence`).

## 5. Manajemen Koleksi dan Format File Keluaran

Bagian ini mendefinisikan cara aplikasi mengumpulkan alamat hasil pencarian menjadi file yang bersih dan mudah dipakai ulang.

### Aturan Pengumpulan dan Deduplikasi

1. Normalisasi alamat sebelum disimpan: menyeragamkan huruf kecil pada host, menghapus fragmen `#...` dan parameter pelacakan umum (`utm_*`), serta mengekstrak domain utama (`root_domain`) dan host lengkap.
2. Deduplikasi otomatis lintas sumber dan lintas sesi: jika alamat yang sama ditemukan dari DuckDuckGo, redirect situs lain, dan sesi scan hari berikutnya, aplikasi tidak menulis baris ganda, melainkan memperbarui kolom `last_seen_at` dan menambahkan sumber baru ke daftar asal temuan.
3. Mode gabung (append/merge): menjalankan pemindaian baru dapat langsung digabungkan ke file koleksi atau database lokal yang sudah ada tanpa menimpa temuan lama.
4. Pemisahan keluaran berdasarkan tingkat keyakinan dan peran: pengguna dapat mengekspor hanya alamat `confirmed` bertipe `direct` dan `mirror`, atau menyertakan seluruh kategori (termasuk `compromised` dalam bentuk URL lengkap).

### Format File Keluaran

| Format File | Isi dan Kegunaan | Prioritas |
|---|---|---|
| Daftar koleksi Markdown (`.md`, format utama) | Dokumen rapi dan mudah dibaca, dikelompokkan berdasarkan peran (`direct`, `mirror`, `compromised`, `review`) dalam bentuk tabel atau daftar poin. Alamat ditulis dalam code span (backtick) agar aman dan tidak terklik tidak sengaja, mendukung mode URL lengkap atau domain saja tanpa duplikat | P0 |
| Tabel rincian (`.csv`, UTF-8) | Kolom lengkap: `url`, `domain`, `relationship_type`, `score`, `verdict`, `discovered_from`, `final_url`, `evidence_summary`, `first_seen_at`, `last_seen_at` | P0 |
| Data terstruktur (`.json`) | Objek lengkap tiap situs termasuk `redirect_chain`, `outbound_related_domains`, daftar `evidence` terperinci, dan sidik jari halaman | P0 |
| Format ekspor tambahan (opsional) | Format `hosts`, AdGuard/Pi-hole blocklist, atau tabel ringkas siap lapor ke `aduankonten.id` (dipilih lewat opsi format saat ekspor) | P1 |

## 6. Kebutuhan Fungsional (Prioritas P0, P1, P2)

### 6.1. Pencarian Kandidat (Discovery)

| ID | Kebutuhan | Prioritas | Dukungan Target |
|---|---|---|---|
| D1 | Pencarian alamat lewat mesin pencari ganda (DuckDuckGo, Bing, Google Custom Search atau SerpAPI) memakai `discovery_queries` | P0 | CLI penuh; Extension lewat pembacaan tab SERP atau API opsional |
| D2 | Impor daftar alamat atau keyword awal (seed URL, file `.md`/`.txt`/`.csv`, atau daftar publik komunitas) untuk ekspansi tanpa keyword | P0 | CLI dan Extension |
| D3 | Penelusuran tautan keluar, tautan AMP, dan redirect dari halaman yang ditemukan untuk menemukan alamat situs judi lain yang terkait | P0 | CLI dan Extension |
| D4 | Deduplikasi kandidat lintas sumber sebelum dan sesudah pemindaian | P0 | CLI dan Extension |
| D5 | Pemantauan Certificate Transparency (`crt.sh` atau CertStream) dan newly registered domains (NRD) | P1 | CLI penuh; Extension via API opsional |
| D6 | Penjadwalan pencarian rutin (misal harian) untuk terus memperbarui file koleksi lokal | P1 | CLI (cron/scheduler) |

### 6.2. Pemindaian dan Verifikasi (Scanning)

| ID | Kebutuhan | Prioritas | Dukungan Target |
|---|---|---|---|
| S1 | Unduh dan periksa halaman dengan batas ukuran respons (nilai awal 5 MB), timeout (15 detik), dan rate limit per domain | P0 | CLI dan Extension |
| S2 | Ikuti rantai redirect (HTTP 301/302, meta refresh, pengalihan JS sederhana) hingga batas hop maksimum (nilai awal 5) dan catat alamat akhir | P0 | CLI dan Extension |
| S3 | Render JavaScript dengan headless browser (Playwright) pada CLI saat flag `--js` dipakai, serta pembacaan DOM ter-render langsung pada Extension | P1 (CLI) / P0 (Ext) | CLI dan Extension |
| S4 | Ikuti tombol login, daftar, dan link alternatif untuk menemukan domain mirror aktif | P1 | CLI dan Extension |
| S5 | Deteksi cloaking dengan membandingkan respons antar User-Agent (browser vs crawler) dan Referer mesin pencari | P1 | CLI |
| S6 | Simpan snapshot teks atau screenshot halaman sebagai bukti opsional untuk tinjauan | P2 | CLI (Playwright); Extension (`captureVisibleTab`) |

### 6.3. Klasifikasi dan Pivot Keterkaitan

| ID | Kebutuhan | Prioritas | Dukungan Target |
|---|---|---|---|
| K1 | Skoring keyword berbobot dari konfigurasi pengguna (literal, normalisasi leetspeak/homoglyph, regex) beserta daftar bukti | P0 | CLI dan Extension |
| K2 | Deteksi sinyal non-keyword (struktur pendaftaran dan pembayaran bank/QRIS, widget RTP, injeksi AMP, pengurangan skor konteks berita) | P0 | CLI dan Extension |
| K3 | Klasifikasi peran keterkaitan (`direct`, `mirror`, `compromised`, `affiliate`, `shared_infra`) dan pengelolaan whitelist | P0 | CLI dan Extension |
| K4 | Sidik jari struktur halaman (hash favicon, hash template HTML, ID livechat/analytics) untuk mengenali kloningan operator yang sama | P1 | CLI dan Extension |
| P1 | Pivot jaringan berdasarkan IP, ASN, nameserver, sertifikat TLS, dan sidik jari halaman; seluruh hasil pivot masuk antrean scan dulu sebelum masuk file koleksi | P1 | CLI; Extension via API eksternal |

### 6.4. Pengumpulan File dan Antarmuka

| ID | Kebutuhan | Prioritas | Dukungan Target |
|---|---|---|---|
| O1 | Simpan dan gabungkan (merge) hasil temuan ke penyimpanan lokal dan ekspor ke file `.md` (format utama, domain atau URL), `.csv`, dan `.json` tanpa duplikat | P0 | CLI dan Extension |
| O2 | Pisahkan ekspor untuk daftar `confirmed`, daftar `review` (ragu-ragu), dan daftar `compromised` (situs sah yang disusupi) | P0 | CLI dan Extension |
| O3 | Opsi format ekspor tambahan (`hosts`, AdGuard/Pi-hole, atau format ringkas laporan `aduankonten.id`) | P1 | CLI dan Extension |
| O4 | Pembersihan dan pengecekan ulang berkala untuk menandai alamat pada file koleksi yang sudah mati atau tidak lagi berisi judi online | P2 | CLI |
| U1 | Antarmuka CLI (`discover`, `scan`, `relate`, `keywords`, `export`) | P0 (jika Target A) | CLI |
| U2 | Antarmuka Browser Extension (Popup tab aktif, Side Panel daftar alamat terkumpul & tombol unduh file, halaman Options keyword) | P0 (jika Target B) | Extension |

## 7. Spesifikasi Per Target Implementasi

### 7.1. Target A: Script Python CLI

Berjalan di macOS, Linux, dan Windows menggunakan Python 3.11 atau lebih baru.

#### Rancangan Perintah Terminal

```text
judol-scan discover [--queries file_query.md] [--source ddg,bing,serpapi] [--limit 200] [--out kandidat.md]
judol-scan scan <url_atau_file> [--mode keyword|keywordless|hybrid] [--depth 2] [--js] [--merge db.sqlite]
judol-scan relate <domain> [--pivot links,redirect,ssl,dns,fingerprint] [--depth 2]
judol-scan keywords list | add <kata> --weight <nilai> | remove <kata> | import <file> | export <file>
judol-scan export <db.sqlite> --format md|csv|json|hosts|adguard|aduankonten [--granularity domain|url] [--verdict confirmed] [--out judol-list.md]
```

#### Ketentuan Teknis CLI

- Menggunakan pemindaian paralel asinkron dengan batas konkurensi dan rate limit per domain yang dapat diatur.
- Menyimpan antrean dan seluruh hasil ke database SQLite lokal sebagai sumber kebenaran koleksi, sehingga pemindaian yang terhenti tidak kehilangan data dan ekspor ke file `.md`/`.csv`/`.json` selalu bersih dari duplikat.
- Memakai HTTP client ringan secara bawaan; Playwright hanya aktif jika pengguna memakai `--js`, berjalan tanpa profil kredensial demi keamanan.
- Mencatat status `blocked` ketika menemui CAPTCHA, HTTP 403, atau HTTP 429 dan melanjutkan pemindaian alamat berikutnya.

### 7.2. Target B: Browser Extension (Manifest V3)

Ditargetkan pertama untuk browser berbasis Chromium (Chrome, Edge, Brave), dengan wrapper API terpisah agar mudah diadaptasi ke Firefox.

#### Komponen Antarmuka Extension

1. Popup ringkas menampilkan status situs yang sedang dibuka, skor risiko, kategori keterkaitan, daftar bukti utama, serta tombol Pindai Ulang, Pindai Semua Tautan di Halaman, Simpan ke Daftar, dan Tambah ke Whitelist.
2. Side Panel menampilkan daftar alamat situs judi yang sudah terkumpul, filter berdasarkan status (`confirmed`, `review`) dan peran (`direct`, `mirror`, `compromised`, `affiliate`), rincian rantai redirect, serta tombol Unduh File (`.md`, `.csv`, `.json`).
3. Halaman Options menyediakan manajemen keyword kustom (tambah, ubah, hapus, bobot, regex), daftar whitelist, pilihan mode pindai otomatis atau manual, serta impor/ekspor `config.json`.

#### Standar Kualitas UI Extension

Jika Target B dipilih untuk dibangun, implementasi antarmuka wajib memenuhi syarat berikut:

- Arah visual (`DESIGN.md` atau panduan warna, tipografi, dan nuansa dari pengguna) ditetapkan sebelum penulisan kode UI dimulai.
- Setiap tampilan data (Popup, Side Panel, daftar keyword) menyediakan tiga kondisi: kondisi kosong saat belum ada alamat terkumpul, kondisi memuat saat pemindaian berjalan, dan kondisi galat saat halaman tidak bisa dipindai (misal halaman `chrome://`) atau file impor tidak valid.
- Seluruh kontrol dapat dioperasikan lewat keyboard (`Tab`, `Enter`, `Space`, `Escape`), memiliki indikator fokus terlihat, dan memenuhi rasio kontras WCAG AA (minimal 4.5:1 untuk teks biasa dan 3:1 untuk teks besar).
- Hanya menampilkan data riil hasil pemindaian; tidak boleh ada angka statistik buatan atau kontrol tombol tanpa fungsi nyata.

## 8. Skema Data Bersama

Contoh di bawah menggunakan domain cadangan `.example` sesuai RFC 2606 sebagai ilustrasi format.

### Contoh Konfigurasi (`config.json`)

```json
{
  "scan_mode": "hybrid",
  "use_builtin_heuristics": true,
  "thresholds": {
    "review": 30,
    "confirmed": 60
  },
  "default_export": {
    "format": "md",
    "md_style": "table",
    "granularity": "url",
    "include_relationships": [
      "direct",
      "mirror"
    ]
  },
  "limits": {
    "max_depth": 2,
    "max_redirects": 5,
    "max_body_mb": 5,
    "timeout_seconds": 15,
    "requests_per_second_per_domain": 2,
    "max_workers": 20
  },
  "discovery_queries": [
    "site:.ac.id \"slot gacor\"",
    "link alternatif togel online"
  ],
  "keywords": [
    {
      "pattern": "link alternatif",
      "type": "literal",
      "weight": 20,
      "enabled": true
    },
    {
      "pattern": "deposit\\s+(pulsa|qris|dana)",
      "type": "regex",
      "weight": 25,
      "enabled": true
    }
  ],
  "whitelist_domains": [
    "kominfo.go.id",
    "komdigi.go.id"
  ],
  "negative_context_phrases": [
    "pemberantasan judi online",
    "satgas judi online"
  ]
}
```

### Contoh Struktur Output (`judol-results.json`)

```json
{
  "first_seen_at": "2026-12-05T14:30:00Z",
  "last_seen_at": "2026-12-05T14:30:00Z",
  "url": "https://domain-tujuan.example/register",
  "root_domain": "domain-tujuan.example",
  "status": "completed",
  "scan_mode": "keywordless",
  "score": 80,
  "verdict": "confirmed",
  "relationship_type": "direct",
  "discovered_from": [
    "https://contoh-kampus.example/promo"
  ],
  "redirect_chain": [
    "https://contoh-kampus.example/promo",
    "https://domain-tujuan.example/register"
  ],
  "outbound_related_domains": [
    "mirror-lain.example"
  ],
  "evidence": [
    {
      "rule_id": "redirect_cross_domain",
      "source": "heuristic",
      "weight": 30,
      "detail": "Pengalihan langsung dari situs eksternal menuju /register"
    },
    {
      "rule_id": "payment_method_cluster",
      "source": "heuristic",
      "weight": 25,
      "detail": "Ditemukan daftar bank lokal dan QRIS pada formulir pendaftaran"
    },
    {
      "rule_id": "game_provider_iframe",
      "source": "heuristic",
      "weight": 25,
      "detail": "Terdapat embed penyedia permainan slot eksternal pada halaman"
    }
  ]
}
```

### Contoh File Koleksi Utama (`judol-list.md`)

```markdown
# Daftar Situs Judi Online Terdeteksi

Terakhir diperbarui: 2026-12-05T14:30:00Z
Total terkonfirmasi: 2

## Penyedia Langsung (`direct`)

| Alamat | Domain | Skor | Sumber Temuan | Pertama Ditemukan |
|---|---|---|---|---|
| `https://domain-tujuan.example/register` | `domain-tujuan.example` | 80 | `contoh-kampus.example` | 2026-12-05 |

## Mirror / Link Alternatif (`mirror`)

| Alamat | Domain | Skor | Sumber Temuan | Pertama Ditemukan |
|---|---|---|---|---|
| `https://mirror-lain.example/` | `mirror-lain.example` | 72 | `domain-tujuan.example` | 2026-12-05 |
```

## 9. Kebutuhan Non-Fungsional dan Keamanan

| Aspek | Ketentuan |
|---|---|
| Operasi pasif dan kepatuhan | Hanya melakukan permintaan baca (`GET` dan `HEAD`), mematuhi rate limit, mematuhi syarat layanan API yang digunakan, tidak berinteraksi dengan akun situs target, dan berhenti mencatat status `blocked` saat bertemu CAPTCHA atau blokir akses. |
| Keamanan dan isolasi | Membatasi ukuran respons (nilai awal 5 MB). Pada CLI, JavaScript tidak dijalankan secara bawaan dan browser headless (`--js`) dijalankan terisolasi tanpa kredensial pengguna. Pada Extension, pembacaan halaman bersifat read-only tanpa klik otomatis. |
| Privasi lokal | Seluruh konfigurasi, database koleksi, dan file ekspor tersimpan lokal di perangkat pengguna. Permintaan ke layanan eksternal hanya aktif bila pengguna memasang kunci API sendiri. |
| Keandalan dan ketahanan file | Tahan terhadap domain mati, timeout, sertifikat bermasalah, dan redirect melingkar. Kegagalan per alamat tercatat tanpa menghentikan sesi, dan hasil yang sudah terkumpul tidak hilang bila proses berhenti mendadak. |
| Kinerja (target rancangan) | Pada Python CLI tanpa render JS, ditargetkan mampu memindai minimal 5.000 domain per jam dengan 20 pekerja paralel (target rancangan yang diuji melalui benchmark Fase 1). Pada Browser Extension, kapasitas mengikuti batas tab dan sumber daya browser. |

## 10. Metrik Keberhasilan dan Evaluasi Kualitas File

Seluruh angka di bawah ini adalah target evaluasi (belum diukur) yang diuji menggunakan dataset sampel berlabel sejak Fase 1.

| Metrik | Cara Pengukuran | Target Evaluasi |
|---|---|---|
| Precision file koleksi utama | Sampel acak 200 alamat dari kategori `confirmed` diperiksa manual | 95% atau lebih benar terkait judi online |
| Bebas duplikat pada file hasil | Pemeriksaan otomatis keunikan alamat pada file ekspor `.md`, `.csv`, dan `.json` setelah merge lintas sesi | 0 duplikat |
| Recall terhadap daftar acuan | Persentase alamat pada daftar acuan publik atau laporan uji yang berhasil ditemukan secara mandiri | 80% atau lebih pada Fase 3 |
| Pemisahan situs sah yang disusupi | Pemeriksaan bahwa domain utama situs `compromised` tidak tercampur ke daftar domain `direct`/`mirror` | 0% tercampur pada ekspor domain penyedia |
| Beban tinjauan manual | Persentase kandidat yang masuk kategori `review` | 20% atau kurang setelah kalibrasi bobot |

## 11. Rencana Rilis Bertahap

| Fase | Ruang Lingkup | Hasil |
|---|---|---|
| Fase 1: MVP Pengumpul Alamat | Implementasi target pilihan pertama (CLI atau Extension), konfigurasi keyword dan whitelist (`config.json`), pencarian berbasis keyword dan tanpa keyword dasar (D1 sampai D4), pemindaian dan redirect (S1, S2), skoring dan klasifikasi peran (K1 sampai K3), deduplikasi + ekspor file `.md`, `.csv`, dan `.json` (O1, O2), serta sampel uji awal untuk mengukur precision | Aplikasi siap dipakai mencari situs judi online (dengan atau tanpa keyword) dan menghasilkan file daftar alamat `.md` yang bersih dan terverifikasi |
| Fase 2: Perluasan Cakupan dan Anti-Cloaking | Render JS pada CLI (S3), penelusuran tombol login/daftar/link alternatif (S4), deteksi cloaking berbasis User-Agent dan Referer (S5), sidik jari halaman (K4), serta opsi format ekspor tambahan `hosts`/AdGuard/`aduankonten.id` (O3) | Cakupan penemuan meningkat pada situs dinamis dan mirror yang disembunyikan |
| Fase 3: Ekspansi Jaringan dan Pemeliharaan Koleksi | Pemantauan CT log dan domain baru (D5), penjadwalan rutin (D6), pivot infrastruktur IP/ASN/nameserver/SSL dengan aturan antrean scan (P1), snapshot bukti opsional (S6), serta cek ulang berkala alamat mati (O4) | File koleksi terus bertambah otomatis dari jaringan operator yang sama dan tetap terawat dari alamat yang sudah mati |

## 12. Risiko dan Mitigasi

| Risiko | Dampak | Mitigasi |
|---|---|---|
| Salah deteksi masuk ke file hasil utama | File koleksi kotor oleh situs berita, bank, atau domain umum | Terapkan whitelist, filter konteks berita, batas skor keyword tunggal, dan pisahkan skor menengah ke daftar `review` |
| Pembatasan permintaan atau CAPTCHA dari mesin pencari | Penemuan kandidat baru terhambat | Gunakan banyak sumber discovery, terapkan jeda permintaan, gunakan API pencarian resmi bila tersedia, dan hentikan target terblokir tanpa bypass |
| Cloaking dan halaman dirender JavaScript | Alamat judi terlewat saat diunduh mentah | Gunakan opsi Playwright pada CLI atau pembacaan DOM langsung pada Extension, serta uji lintas User-Agent dan Referer |
| Situs sah yang disusupi tercampur dengan penyedia judol | Pengguna bisa keliru menganggap domain kampus atau instansi sebagai penyedia judi | Pisahkan tipe `compromised` secara tegas dan simpan pada level URL halaman terinjeksi |
| Batasan teknis Browser Extension (CORS dan izin host) | Tidak bisa melakukan query DNS/CT log langsung atau scan massal ribuan domain sekaligus | Batasi Extension untuk pencarian sambil berselancar dan daftar ringan; gunakan Python CLI untuk pengumpulan massal dan pivot infrastruktur |

## 13. Keputusan Terbuka Sebelum Implementasi

Sebelum penulisan kode Fase 1 dimulai, tentukan tiga hal berikut:

1. Target pertama yang ingin dibangun: Script Python CLI (cocok untuk pencarian dan pengumpulan massal langsung ke file) atau Browser Extension Chromium (cocok untuk mengumpulkan alamat sambil berselancar).
2. Gaya tampilan file utama `.md` bawaan: apakah ingin berbentuk **tabel Markdown** (alamat, domain, skor, sumber, tanggal) atau **daftar poin ringkas** per kategori, serta apakah menyimpan **URL lengkap**, **domain saja**, atau keduanya.
3. Sumber pencarian awal untuk Fase 1: apakah sudah memiliki API key mesin pencari (seperti SerpAPI, Bing, atau Google Custom Search), atau mulai dari sumber gratis (DuckDuckGo, seed URL, ekspansi tautan, dan daftar publik) serta apakah sudah ada file daftar keyword awal yang ingin diimpor.
