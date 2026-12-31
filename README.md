# Webcam Aing

Ubah kamera & mikrofon HP (Android & iOS) menjadi **virtual webcam asli** di laptop Windows lewat **Wi-Fi LAN (QR Code)** atau **Kabel USB (ADB)** — langsung jalan di browser HP tanpa perlu install APK, lengkap dengan **aplikasi `.exe` + Windows System Tray**.

## Fitur Lengkap
1. **Wi-Fi WebRTC (QR Code)** — streaming low-latency memakai hardware encoder HP (H.264/VP8).
2. **Kabel USB Direct Mode (Android ADB)** — tunnel `adb reverse` (`http://localhost:8444/phone?mode=usb`), otomatis membuka halaman di HP, tanpa butuh Wi-Fi dan tanpa peringatan SSL.
3. **Kontrol Kamera & Transformasi Dua Arah (HP ↔ Laptop)**:
   - Ganti kamera **Depan ↔ Belakang** tanpa memutus stream (`replaceTrack`).
   - Resolusi **720p / 1080p**, Frame Rate **30 / 60 FPS**, dan mode orientasi **Penuh (Crop) / Utuh (Letterbox)**.
   - **Flip Horizontal (Mirror)**, **Flip Vertikal**, **Rotasi Manual (0° / 90° / 180° / 270°)**.
   - **Zoom (1.0× – 4.0×)** (otomatis memakai zoom optik/HW HP jika didukung, atau digital zoom di laptop).
   - **Flash / Torch** untuk kamera belakang.
   - **Screen Wake Lock** + **Mode Hemat Layar (Blackout)** di HP.
4. **Mikrofon HP → Laptop (Audio)** — streaming suara dari mic HP ke perangkat output audio Windows / Virtual Audio Cable, lengkap dengan **Volume/Gain, Mute, dan Live VU Meter**.
5. **Driver Virtual Camera Custom `"Webcam Aing"`** — mendukung **`OBS Virtual Camera`** langsung tanpa setup, serta menyediakan installer 1-klik **`install-driver-webcam-aing.bat`** (UnityCapture) agar nama device di Zoom/Meet/Discord tampil sebagai **`Webcam Aing`**.
6. **Aplikasi Desktop `.exe` + Windows System Tray** — klik kanan ikon di System Tray Windows untuk buka Dashboard, hubungkan USB, ganti kamera, mirror, putar 90°, atau ubah resolusi.

---

## Cara Pakai Cepat

### Opsi A — Download Rilis Siap Pakai (Windows `.exe`)
1. Unduh **`WebcamAing-v0.1.0-windows-x64.zip`** dari halaman [GitHub Releases](https://github.com/Blanksite/webcam-aing/releases).
2. Ekstrak folder zip-nya, lalu jalankan **`WebcamAing\WebcamAing.exe`**.
3. Ikon kamera muncul di **Windows System Tray** dan Dashboard otomatis terbuka di `http://127.0.0.1:8080`.
4. Scan QR Code pakai HP (di Wi-Fi/Hotspot yang sama) atau colok kabel USB Android lewat tab **Kabel USB (ADB)**.

### Opsi B — Jalankan dari Source Code (`uv` + Python 3.11+)
```powershell
git clone https://github.com/Blanksite/webcam-aing.git
cd webcam-aing
uv sync --python 3.11
uv run webcam-aing            # Mode terminal
uv run webcam-aing --tray     # Mode Windows System Tray
```

Untuk mem-build `.exe` sendiri:
```powershell
uv run python build_exe.py
```

---

## Panduan Mode Khusus

### 1. Mode Kabel USB (Android)
1. Aktifkan **USB Debugging** di *Opsi Pengembang (Developer Options)* HP Android kamu.
2. Colok kabel USB ke laptop (pilih *Izinkan USB Debugging* jika muncul popup di HP).
3. Di Dashboard Laptop, klik tab **🔌 Kabel USB (ADB)** → klik **⚡ Hubungkan USB & Buka di HP**.
4. Browser HP otomatis membuka `http://localhost:8444/phone?mode=usb` tanpa peringatan SSL — tekan **Mulai Kamera & Sambungkan**.

### 2. Nama Kamera Custom `"Webcam Aing"` di Zoom / Meet / Discord
Secara default aplikasi dapat langsung memakai **OBS Virtual Camera** (jika OBS Studio sudah terinstall di Windows).
Jika ingin kamera muncul dengan nama **`Webcam Aing`** (atau belum punya OBS Virtual Camera):
1. Klik dua kali **`install-driver-webcam-aing.bat`** lalu setujui prompt **Administrator (UAC)**.
2. Skrip akan mengunduh filter resmi [UnityCapture](https://github.com/schellingb/UnityCapture) dan mendaftarkannya dengan nama **`Webcam Aing`**.
3. Restart **Webcam Aing** (dan Zoom/Meet/Discord). Aplikasi otomatis memilih **`Webcam Aing`**!
*(Untuk menghapus registrasi driver kapan saja, jalankan `uninstall-driver-webcam-aing.bat`.)*

### 3. Menggunakan Mikrofon HP di Zoom / Google Meet / Discord
1. Install **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)** (gratis) agar Windows punya perangkat Virtual Mic.
2. Di Dashboard **Webcam Aing**, aktifkan **Aktifkan Mic HP** lalu pilih output **`CABLE Input (VB-Audio Virtual Cable)`**.
3. Di Zoom / Google Meet / Discord, pilih mikrofon **`CABLE Output (VB-Audio Virtual Cable)`**.
*(Tanpa VB-Cable, kamu tetap bisa mengetes audio masuk lewat speaker/headset laptop atau virtual loopback yang sudah ada.)*

## Pengujian
```powershell
uv run pytest -v
```
