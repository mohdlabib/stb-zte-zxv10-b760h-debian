# Instalasi Gum MiniServ langkah demi langkah

Target: Debian di microSD, Android stok tetap utuh. Waktu total ±1 jam (sebagian besar menunggu backup dan build).

## 0. Yang dibutuhkan

| Item | Catatan |
| --- | --- |
| Kabel **USB A-to-A** (male-male) | Untuk mode download MediaTek (BROM/preloader) |
| microSD ≥ 4 GB | Isinya akan **dihapus** |
| PC Windows 10/11 atau Linux | Python ≥ 3.9 dan Git |
| **Zadig** (khusus Windows) | <https://zadig.akeo.ie>, untuk memasang driver WinUSB ke preloader (`0E8D:2000`) |
| Host build dengan Docker | Linux/WSL2 lokal, atau server Linux lewat SSH (`scripts/build.sh --remote host`) |
| Opsional: adaptor USB-TTL 3.3 V | Untuk log serial `ttyMT0` 115200 8N1 kalau ada masalah boot |

## 1. Pasang mtkclient

```powershell
python tools\b760h.py setup
python tools\b760h.py doctor
```

`setup` membuat virtualenv di `.tools\venv` dan memasang mtkclient versi yang di-pin (`v2.1.4.1`).

**Windows: driver WinUSB (sekali saja).** Preloader B760H hanya muncul ±2,5 detik setelah listrik
dicolok, dan tanpa driver Windows tidak bisa membukanya. Jalankan Zadig sebagai Administrator:

1. **Device → Create New Device**, nama `MT65xx Preloader`, USB ID `0E8D` `2000` (kotak ketiga kosong).
2. Driver target **WinUSB**, lalu **Install Driver**.
3. Cabut-colok listrik STB 2–3 kali (kabel USB terpasang) agar Windows menyelesaikan instalasi.
   `doctor` menampilkan `WinUSB : driver package for 0E8D:2000 installed`.

`b760h.py` menjalankan mtkclient lewat `tools/mtk_winusb.py`: backend WinUSB native (bukan UsbDk, yang
macet pada preloader singkat ini) plus beberapa perbaikan protokol DA legacy MT8127. Lihat docstring file itu.

## 2. Backup penuh (WAJIB)

```powershell
python tools\b760h.py backup
```

1. Jalankan perintah di atas. Tool akan menunggu perangkat.
2. Cabut adaptor listrik STB.
3. Colok kabel USB A-to-A ke port USB STB (kalau tidak terdeteksi, coba port USB satunya), lalu ke PC.
4. Colok adaptor listrik. mtkclient akan masuk mode download dan membaca seluruh eMMC (±3,7 GB, 10–30 menit).

Hasilnya `backup\<timestamp>\`:
- `emmc_user.bin`: dump eMMC penuh
- `partitions\*.bin`: per partisi, beserta `SHA256SUMS`
- `input\boot.img`: salinan BOOTIMG Anda, dipakai sebagai dasar build

Tool memvalidasi bahwa `BOOTIMG`/`RECOVERY` berisi boot image ZTE dan MBR valid. Kalau validasi gagal,
**berhenti**: layout box Anda berbeda dari `device/scatter.txt`.

> Salin folder `backup\` ke tempat lain (cloud/flashdisk). Isinya NVRAM dan ZTECFG yang unik untuk box ini.

## 3. Konfigurasi build (opsional)

```powershell
copy config\b760h.conf.example config\b760h.conf
type $env:USERPROFILE\.ssh\id_ed25519.pub > config\authorized_keys
```

Di `config\b760h.conf` Anda bisa mengatur hostname, mirror Debian, IP cadangan, user tambahan,
dan `B760H_SSH_PASSWORD_AUTH=no` (login hanya pakai key).

## 4. Build

Remote lewat SSH ke host Linux ber-Docker (jalankan dari Git Bash):

```bash
scripts/build.sh --remote gumserv --cpus 2
```

Atau langsung di Linux/WSL2: `scripts/build.sh`.

Catatan host build:
- Container berjalan `--privileged`, karena `mmdebstrap` butuh mount di dalam chroot.
- Kalau host belum bisa menjalankan binary ARM, build mendaftarkan handler binfmt `b760h-qemu-arm` sementara dan **menghapusnya** di akhir.
- Butuh ±6 GB disk kosong dan 15–40 menit.

Hasil di `out\`: `b760h-sdcard.img`, `credentials.txt`, `initramfs\` (overlay ramdisk), `SHA256SUMS`.
Kalau `input\boot.img` sudah ada saat build, `boot-debian.img` ikut dibuat. Kalau belum (misalnya build
dijalankan sebelum backup), buat boot image di PC sesudah backup:

```powershell
python tools\b760h.py build-boot      # input\boot.img + out\initramfs -> out\boot-debian.img
```

## 5. Tulis microSD

Pilih salah satu:
- **Rufus / balenaEtcher**: pilih `out\b760h-sdcard.img`, lalu target kartu SD.
- **Script** (PowerShell sebagai Administrator):
  ```powershell
  Get-Disk
  .\scripts\windows\write-sdcard.ps1 -DiskNumber <N> -Image .\out\b760h-sdcard.img -Verify
  ```

Kalau Windows menawarkan "Format disk", klik **Cancel**.

## 6. Flash boot image

```powershell
python tools\b760h.py flash-boot out\boot-debian.img --verify
```

Urutan sambung sama seperti saat backup. Ketik `FLASH` saat diminta. `--verify` membaca ulang partisi
(perlu cabut-colok sekali lagi) dan membandingkan SHA-256.

## 7. Boot pertama

1. Masukkan microSD ke STB dan colok kabel LAN.
2. Nyalakan box. Boot pertama melakukan **reboot sekali** otomatis untuk memperbesar partisi ke seluruh kartu.
3. Cari IP-nya:
   - Router: lihat daftar DHCP (hostname `gum-miniserv`, atau `B760H_HOSTNAME` di config Anda).
   - Kabel langsung ke laptop: set IP laptop `192.168.2.1/24`, lalu `ssh root@192.168.2.2`.
4. Login dengan SSH key Anda, atau password root dari `out\credentials.txt`. Langsung jalankan `passwd`.

LED power hijau berarti Debian jalan. LED network hijau berarti DHCP berhasil.

Opsional, dashboard monitoring: `b760h-monitoring install`, lalu buka `http://<ip-box>:8090`.
Lanjutkan ke [USAGE.md](USAGE.md).

## Kembali ke Android

| Cara | Efek |
| --- | --- |
| Cabut microSD, lalu reboot | Android stok (boot image dual-boot tetap terpasang) |
| `b760h-reboot android` di Debian | Android untuk satu kali boot |
| `python tools\b760h.py restore-boot` | Boot image stok dipulihkan, 100% kembali seperti semula |
