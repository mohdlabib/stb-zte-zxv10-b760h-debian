# Gum MiniServ

**Server mini hemat daya dari STB bekas IndiHome**: Debian untuk STB ZTE ZXV10 B760H.

Menjalankan **Debian 12 (bookworm, armhf)** secara native di set-top box ZTE ZXV10 B760H
(MediaTek MT8127/MT8685, RAM 1 GB, eMMC 4 GB), memakai kernel stok ZTE 3.4.67.
Android stok **tetap ada**: kartu microSD Debian dicolok, box boot Debian. Kartu dicabut, box boot Android seperti biasa.

> Proyek ini menulis ulang dan memperbaiki
> [ndunks/indihome-zte-zxv10-b760h-debian](https://github.com/ndunks/indihome-zte-zxv10-b760h-debian)
> (Mochamad Arifin, 2020). Terima kasih untuk riset awalnya: layout partisi, initramfs custom,
> dan temuan bahwa LK tidak memverifikasi signature boot image.

## Apa yang berbeda dari upstream

| Masalah di upstream | Solusi di sini |
| --- | --- |
| Box **reboot tiap ~6 menit** kalau Android dimatikan (bug "Known bugs" yang tidak pernah selesai) | Watchdog ZTE di kernel di-reverse-engineer: kernel menunggu pesan netlink (unit **17**) dari `libCrashRestore.so`. `src/ztebw` mengirim handshake yang sama, jadi Debian jalan **tanpa Android**. Detail: [docs/REVERSE-ENGINEERING.md](docs/REVERSE-ENGINEERING.md) |
| Debian di-chroot di bawah Android, dan Android dimatikan/dihidupkan lewat script | Debian jadi **PID 1** (sysvinit) lewat `switch_root`. Tidak ada proses Android yang berjalan. |
| Rootfs ditulis ke partisi `usrdata` (753 MB, menghapus data Android) | Rootfs di **microSD** (auto-resize ke seluruh kartu). eMMC hanya diubah di partisi `BOOTIMG`. |
| Gagal boot = box mati | Ramdisk **fallback ke Android stok** di setiap error. Cabut SD = Android normal. |
| `make android_under_debian` tidak ada di Makefile, `tool/mkimage` hilang, submodule via SSH | Tool Python murni (`tools/mtkimg.py`) untuk unpack/repack boot image ZTE+MTK. Round-trip byte-identik, ada unit test. |
| Debian buster (EOL) armel, butuh host Linux + sudo + loop mount | Debian 12 **armhf** (VFPv4/NEON), build di Docker (lokal atau remote via SSH) |
| Telnet root tanpa password di port 1234, DDNS Cloudflare pribadi ikut di initramfs | Dropbear SSH (key + password acak per build), tanpa telnet. Kode pribadi dibuang. |
| Flash pakai SP Flash Tool Linux + scatter manual | `tools/b760h.py` (mtkclient, Windows/Linux): backup penuh, validasi layout, flash dan restore BOOTIMG |
| Boot image dibuat dari kernel/ramdisk firmware milik upstream | Boot image dibuat dari **backup BOOTIMG box Anda sendiri** |

## Cara kerja

```
LK (bootloader stok) ──► kernel 3.4 stok ──► /init (ramdisk dual-boot, busybox)
                                               ├─ microSD berlabel B760H_ROOT ada?
                                               │    ya ─► ztebw (matikan watchdog) ─► switch_root ─► Debian (sysvinit)
                                               └─ tidak / error ─► /init Android stok ─► Android normal
```

## Mulai cepat

Panduan lengkap langkah demi langkah ada di **[docs/INSTALL.md](docs/INSTALL.md)**. Ringkasnya:

1. Siapkan kabel **USB A-to-A**, microSD ≥ 4 GB, Python 3.9+, Git. Di Windows juga perlu driver **WinUSB** via Zadig (lihat docs/INSTALL.md).
2. `python tools/b760h.py setup`, lalu `python tools/b760h.py backup`. Backup **wajib**, dan hasilnya juga menyalin `input/boot.img`.
3. Build: `scripts/build.sh --remote <host-docker>` atau `scripts/build.sh` di Linux.
4. Tulis `out/b760h-sdcard.img` ke microSD (`scripts/windows/write-sdcard.ps1`, Rufus, atau balenaEtcher).
5. `python tools/b760h.py flash-boot out/boot-debian.img --verify`
6. Colok SD + LAN, nyalakan box. Lalu `ssh root@<ip>` (DHCP), atau `ssh root@192.168.2.2` lewat kabel langsung.

Kembali ke stok kapan saja: `python tools/b760h.py restore-boot`.
Setelah box jalan: [docs/USAGE.md](docs/USAGE.md) (akses, monitoring, pemeliharaan, batasan).

## Struktur repo

```
initramfs/        /init dual-boot, boot.conf, manifest overlay ramdisk
rootfs/           daftar paket, overlay /etc & /usr/local, customize.sh (jalan di chroot)
src/ztebw/        handshake watchdog ZTE (C, static)
build/            Dockerfile + build.sh (mmdebstrap, image SD, boot image)
scripts/          build.sh (lokal/remote), windows/write-sdcard.ps1
tools/            mtkimg.py (format boot image), b760h.py (backup/flash via mtkclient)
device/           scatter.txt MT8127 (layout eMMC)
docs/             INSTALL, USAGE, HARDWARE, REVERSE-ENGINEERING, TROUBLESHOOTING
tests/            unit test (python -m unittest discover -s tests)
```

## Status

Diuji di box asli (firmware V70962942, kernel 2020-06-28): boot, reboot berulang, soak test beban CPU
penuh. Panduan pemakaian lengkap: **[docs/USAGE.md](docs/USAGE.md)**.

| Fitur | Status |
| --- | --- |
| Boot Debian dari microSD, fallback Android, resize otomatis ke seluruh kartu | Teruji |
| Watchdog ZTE (reboot 6 menit) | Teruji (`ztebw`), tanpa reboot sendiri |
| Ethernet (`star_eth`), DHCP dengan MAC tetap, IP cadangan 192.168.2.2 | Teruji |
| SSH (dropbear), zram swap, sinkron waktu (chrony), apt | Teruji |
| Monitoring web ringan (Beszel, port 8090): `b760h-monitoring install` | Teruji |
| Tuning: governor `hotplug`, I/O `deadline`, root `noatime,commit=60`, log boot | Teruji |
| Wi-Fi MediaTek (2,4 GHz + 5,8 GHz ch 149–165) dengan failover LAN ke Wi-Fi: `b760h-net wifi-add SSID` | Teruji (helper Android dari partisi system) |
| Nama lokal `<nama>.local` lewat mDNS (avahi) | Teruji |
| HDMI console / GPU / video decode | Tidak didukung (driver closed-source, butuh Android) |

## Keamanan dan risiko

- Flash eMMC selalu berisiko. Tool ini **tidak pernah** menulis PRELOADER, MBR/EBR, NVRAM, PRO_INFO, SECCFG, UBOOT, atau PROTECT_F/S.
- Simpan folder `backup/` di tempat lain juga. Isinya NVRAM/ZTECFG yang unik untuk box Anda.
- `out/credentials.txt` berisi password root hasil generate. Ganti password setelah login pertama, dan pakai SSH key.
- STB ini milik penyedia layanan (IndiHome/Telkom). Pastikan Anda berhak memodifikasinya.

## Lisensi

MIT untuk kode di repo ini (lihat [LICENSE](LICENSE)). Kernel, bootloader, dan blob Android tetap milik ZTE/MediaTek
dan **tidak** disertakan: semuanya diambil dari backup box Anda sendiri saat build.
