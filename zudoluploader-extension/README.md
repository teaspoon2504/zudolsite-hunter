# Zudol List Uploader (Chrome Extension)

Extension Chrome (Manifest V3, Side Panel) untuk mendeteksi field input dan tombol CTA di website tujuan, lalu mengunggah daftar situs Zudol satu per satu dari file `.md`, `.csv`, `.json`, atau `.txt`.

## Cara Memasang di Chrome / Edge / Brave

1. Buka halaman `chrome://extensions` di browser Anda.
2. Aktifkan **Developer mode** di pojok kanan atas.
3. Klik **Load unpacked** lalu pilih folder `zudoluploader-extension` pada proyek ini.
4. Sematkan ikon **ZU (Zudol List Uploader)** di toolbar, lalu klik ikonnya untuk membuka Side Panel.

## Alur Pemakaian

1. Pada bagian **1. Daftar Situs**, klik **Pilih File Daftar** (atau tarik file `zudol-list.md`, `.csv`, `.json`, atau `.txt` hasil dari `zudol-scan`). Pilih apakah alamat yang diambil berupa **URL lengkap** atau **Domain saja**.
2. Buka tab halaman website tujuan tempat daftar akan diunggah.
3. Pada bagian **2. Target Form Halaman**, klik **Pindai Halaman** agar extension mendeteksi otomatis field input alamat dan tombol CTA.
   - Jika halaman memiliki beberapa form atau struktur khusus, klik **Pilih di Halaman** lalu klik langsung elemen input dan tombol CTA pada website (tekan `Escape` untuk batal).
   - Klik **Sorot** untuk memastikan elemen yang dipilih sudah tepat.
   - Jika form membutuhkan field keterangan tambahan, buka **Isi field keterangan tambahan (opsional)**.
4. Pada bagian **3. Otomasi Upload 1 per 1**, atur jeda antar item (detik), lalu klik **Mulai Upload**.
   - Gunakan tombol **Jeda**, **Lanjutkan**, **Lewati**, atau **Berhenti** kapan saja.
   - Jika halaman menampilkan CAPTCHA (reCAPTCHA, hCaptcha, atau Cloudflare Turnstile), otomasi otomatis dijeda agar Anda menyelesaikannya secara manual di browser, lalu klik **Lanjutkan**.
   - Klik **Ulangi yang Gagal** bila ada item yang gagal, atau klik **Unduh Log (.md)** untuk menyimpan laporan hasil upload.
