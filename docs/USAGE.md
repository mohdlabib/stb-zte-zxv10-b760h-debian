# Panduan pemakaian Gum MiniServ

Panduan ini untuk box yang **sudah terpasang** (lihat [INSTALL.md](INSTALL.md) untuk instalasi).
Isinya: status kesiapan, cara akses, monitoring, pemeliharaan, apa yang bisa dan tidak bisa
dijalankan, serta cara kerja pengamanan anti-reboot.

## Status: siap pakai?

**Ya, untuk server headless di jaringan lokal** (diuji di box asli: boot, reboot berulang, soak test
beban CPU penuh, monitoring). Bukan untuk TV box / desktop: HDMI, GPU dan video decode butuh Android.

| Bagian | Status | Catatan |
| --- | --- | --- |
| Boot Debian dari microSD, fallback Android | Teruji | Cabut SD = Android stok |
| Watchdog ZTE (reboot tiap 6 menit) | Teruji | `ztebw` saat boot, `boot_reason=0` di semua boot |
| Ethernet 100 Mbps, DHCP, IP tetap | Teruji | MAC dipertahankan antar boot (lihat di bawah) |
| SSH (dropbear), apt, sinkron waktu (chrony) | Teruji | Login root hanya pakai SSH key |
| zram swap 384 MiB, `/tmp` di RAM, log di RAM | Teruji | |
| Monitoring web (Beszel) | Teruji | Port 8090, sekitar 27 MB RAM total |
| Dashboard CasaOS (tanpa App Store) | Teruji | Opsional, port 80, ±170 MB RAM. Lihat di bawah |
| Resize root ke seluruh microSD | Teruji | Otomatis saat boot pertama |
| Wi-Fi | Eksperimental | `b760h-wifi up`, butuh partisi Android stok |
| HDMI / GPU / video / IR remote | Tidak didukung | Driver closed-source Android |
| Docker / container | Tidak bisa | Kernel 3.4 tanpa overlayfs dan namespace |

Spesifikasi terukur di box ini:

| | |
| --- | --- |
| CPU | 4x Cortex-A7, 598–1508 MHz (governor `hotplug`) |
| RAM | 958 MiB terpakai sistem ±110 MiB saat idle |
| microSD | tulis ±17 MB/s, baca ±20 MB/s (batas antarmuka SD MT8127) |
| Ethernet | 100 Mbps full duplex |
| Suhu CPU | ±47 °C idle (trip point thermal 100/110/117 °C) |
| Daya | ±3–5 W |

## Akses

```sh
ssh root@<ip-box>          # dari laptop yang SSH key-nya dipasang saat build
ssh root@gum-miniserv      # bila router Anda me-resolve hostname DHCP
ssh root@192.168.2.2       # kabel LAN langsung ke laptop (laptop: 192.168.2.1/24)
```

- IP dari DHCP router. IP **tetap sama** antar reboot: LK selalu memberi `mac=FF:FF:FF:FF:FF:FF`
  sehingga kernel membuat MAC acak, jadi `b760h-early` menyimpan MAC boot pertama di
  `/etc/b760h/eth0.mac` dan memakainya terus. Agar IP benar-benar permanen, buat reservasi DHCP di
  router untuk MAC itu.
- Login password untuk **root** lewat jaringan dimatikan (`dropbear -g`) bila build memasang SSH key.
  Password root (`out/credentials.txt`) tetap berlaku di konsol dan untuk `su`.
- Ganti password root setelah login pertama: `passwd`.

## Monitoring (dashboard web)

Dashboard: **http://\<ip-box\>:8090**. Login awal tersimpan di box: `cat /root/beszel-admin.txt`
(ganti password lewat *Settings → Account*).

Menampilkan CPU, RAM, swap, disk, I/O, jaringan, load, dan suhu (sensor `mtktscpu`, `mtktsabb`),
dengan riwayat dan alert (email, Telegram, Discord, dan lain-lain lewat *Settings → Notifications*).

```sh
b760h-monitoring install     # pasang / perbarui (versi di-pin, sha256 diverifikasi)
b760h-monitoring status      # status service + pemakaian RAM
b760h-monitoring uninstall   # hapus service dan binary (data tetap di /var/lib/beszel)
```

Kenapa Beszel, bukan Grafana: Grafana + Prometheus butuh ratusan MB RAM. Hub Beszel (±20 MB) dan
agent (±5–7 MB) punya build resmi ARM 32-bit, dan server lain bisa ditambahkan ke dashboard yang sama
(*Add System*, pasang `beszel-agent` di server itu). Agent lokal hanya mendengar di `127.0.0.1:45876`
dan hanya menerima key milik hub. Kedua service jalan sebagai user `beszel`, dan di-restart otomatis
oleh supervisor kalau berhenti.

## CasaOS (opsional)

CasaOS bisa dijalankan, tetapi **tanpa App Store**. Semua aplikasi App Store adalah container Docker,
dan Docker tidak bisa jalan di kernel 3.4 (tidak ada namespace maupun overlayfs). Installer resmi
`get.casaos.io` juga butuh systemd. `b760h-casaos` memasang paket CasaOS resmi yang sama (versi
di-pin, sha256 diverifikasi) dan menjalankan service-nya lewat sysvinit.

```sh
b760h-casaos install     # ±2 menit; lalu buka http://<ip-box>/ dan buat akun
b760h-casaos status      # status service + RAM
b760h-casaos uninstall   # hapus binary dan service (pengaturan di /etc/casaos tetap)
```

| Fitur CasaOS | Status |
| --- | --- |
| Dashboard, widget CPU/RAM/disk/jaringan, pengaturan, akun | Jalan |
| File manager (upload, download, preview, share) | Jalan |
| Storage: disk USB, format, mount | Jalan |
| Samba share (folder bersama di Windows/HP) | Jalan |
| Cloud drive (Google Drive, Dropbox, OneDrive) lewat rclone | Jalan |
| App Store dan aplikasi (Jellyfin, Nextcloud, dan lain-lain) | **Tidak bisa** (butuh Docker) |

Penyesuaian yang dilakukan installer supaya CasaOS jalan di kernel 3.4:

- Service CasaOS (`gateway`, `message-bus`, `user-service`, `rclone`, `casaos`, `local-storage`) jalan
  sebagai init script sysvinit di bawah `b760h-supervise`, dengan restart otomatis dan log di
  `/var/log/casaos*.log`. `app-management` sengaja tidak dijalankan, karena tanpa Docker service itu
  hanya crash berulang.
- `/usr/local/bin/systemctl`: shim kecil yang meneruskan `systemctl restart smbd` dan sejenisnya dari
  script CasaOS ke `/etc/init.d`.
- Samba 4.17 butuh `SO_REUSEPORT` (Linux 3.9+). Shim `LD_PRELOAD` khusus `smbd`
  (`/usr/local/lib/b760h-noreuseport.so`, sumber di `/usr/local/share/b760h/noreuseport.c`) menganggap
  opsi itu berhasil. gcc hanya dipasang sebentar untuk mengompilasinya, lalu dihapus lagi.
- rclone v1.61.1 resmi (versi yang dipakai CasaOS) di `/usr/local/bin/rclone`, karena rclone 1.60
  dari Debian belum mendukung socket unix.
- `nmbd` dimatikan (hemat RAM). Share tetap bisa dibuka lewat `\\<ip-box>`.

Pemakaian RAM: CasaOS ±170 MB, Beszel ±27 MB, sistem ±110 MB, jadi masih tersisa ±450 MB. Port 80
dipakai CasaOS; kalau perlu web server lain di port 80, pasang dengan
`CASAOS_PORT=8080 b760h-casaos install`.

## Pengamanan anti-reboot dan stabilitas

| Penyebab reboot | Penanganan |
| --- | --- |
| Watchdog ZTE "STB Monitor" (reboot ±6 menit tanpa Android) | Handshake netlink `ztebw` di ramdisk, diulang di `b760h-early` (3x percobaan) |
| Watchdog hardware MTK | Di-kick otomatis oleh thread kernel `wdtk-*`. Hanya reset kalau kernel benar-benar hang (itu pemulihan yang diinginkan) |
| `hang_detect` MTK | Nonaktif tanpa Android (`hang_detect disabled` di dmesg) |
| Kernel panic | `kernel.panic = 10`: reboot otomatis setelah 10 detik, daripada hang tanpa layar |
| Kehabisan RAM | zram swap 384 MiB + `vm.swappiness = 100` |
| Overheat | `b760h-thermald` menurunkan frekuensi CPU bertahap di atas 85 °C (lihat di bawah). Governor `hotplug` (idle 598 MHz) |
| Daemon monitoring crash | Supervisor me-restart dalam 5 detik |

Setiap boot dicatat di **`/var/log/b760h-boot.log`** beserta alasan dari bootloader MediaTek
(`boot_reason=`). Reboot yang tidak Anda lakukan akan terlihat di sini:

```
2026-12-14 20:40:44 boot_reason=0 (power-on or normal reboot)
```

`WATCHDOG reset` atau `KERNEL PANIC` di log ini berarti ada masalah; lihat juga `last -x reboot`.

## Suhu dan pemakaian 24 jam

Tanpa Android, kernel **tidak memuat kebijakan throttling** MediaTek (`thermal_manager` milik
Android yang biasanya melakukannya), jadi zona thermal `mtktscpu` tetap `disabled`. Hasil ukur di
box ini (suhu ruang biasa, box terbuka):

| Kondisi | Suhu CPU |
| --- | --- |
| Idle | ±47 °C |
| Beban penuh 4 core, 10 menit, 1508 MHz | naik ke ±80 °C dan masih naik pelan |
| Batas reset hardware (trip MediaTek) | 117 °C |

Untuk itu `b760h-thermald` (jalan otomatis saat boot) menjaga suhu: di atas `THERMAL_HOT_C` (85 °C)
frekuensi maksimum turun satu tingkat (1508 → 1196 → 1040 → 747 → 598 MHz) setiap 15 detik selama
masih panas, dan naik lagi satu tingkat di bawah `THERMAL_COOL_C` (75 °C). Daemon ini tidak pernah
me-reboot atau mematikan box. Setiap perubahan tercatat: `logread | grep thermald`.

80 °C pada beban penuh masih dalam batas aman chip, dan beban server biasa jauh di bawah itu. Agar
awet dipakai 24 jam: letakkan box di tempat berventilasi (jangan ditumpuk / ditutup), dan pakai
adaptor 12 V asli. Suhu dan riwayatnya terlihat di dashboard monitoring.

## Optimasi yang aktif

Semua bisa diatur di `/etc/default/b760h` (berlaku setelah reboot):

| Setelan | Default | Fungsi |
| --- | --- | --- |
| `CPU_GOVERNOR` | `hotplug` | Idle 598 MHz, naik ke 1508 MHz saat ada beban; throughput sama dengan `performance` (diukur: gzip 200 MB 5,49 s vs 5,45 s), lebih dingin dan hemat |
| `IO_SCHEDULER` | `deadline` | microSD/eMMC tidak butuh optimasi seek ala `cfq` |
| `ZRAM_SIZE_MB` | `384` | Swap terkompresi di RAM, tanpa menulis ke SD |
| `SET_MAC_FROM_CMDLINE` | `1` | MAC tetap antar boot |
| `THERMAL_GUARD` | `1` | Jalankan `b760h-thermald` |
| `THERMAL_HOT_C` / `THERMAL_COOL_C` | `85` / `75` | Batas turun / naik frekuensi |

Lainnya: root di-mount `noatime,commit=60` (lewat `/etc/fstab`) untuk mengurangi tulis ke SD, syslog
di ring buffer RAM (`logread`), `/tmp` di tmpfs 128 MiB, dokumentasi paket tidak dipasang.

> `commit=60` berarti data yang belum di-flush bisa hilang sampai 60 detik bila listrik dicabut
> mendadak. Filesystem tetap konsisten berkat journal ext4. Matikan box dengan `poweroff` bila bisa.

## Pemeliharaan

```sh
apt update && apt upgrade        # update keamanan Debian
chronyc tracking                 # cek sinkron waktu
logread | tail -50               # log sistem (di RAM, hilang saat reboot)
cat /var/log/b760h-boot.log      # riwayat boot
b760h-reboot android             # boot ke Android satu kali
poweroff                         # matikan dengan aman sebelum cabut listrik
```

**Backup microSD**: matikan box, lalu image seluruh kartu di PC (Win32 Disk Imager / `dd`). Kartu
microSD adalah satu-satunya penyimpanan Debian; kartu yang aus bisa merusak data.

## Apa yang bisa dijalankan

Cocok (ringan, ada paket armhf atau binary ARMv7):

- DNS/ad-blocker: AdGuard Home (binary `linux_armv7`) atau Pi-hole (`unbound`, `dnsmasq`)
- File server: Samba, NFS, `rsync`; disk USB 2.0 (ext4, vfat, NTFS lewat `ntfs-3g`/fuse)
- VPN: WireGuard userspace (`wireguard-go`) atau Tailscale (ada `/dev/net/tun`)
- Firewall: `apt install iptables` (tabel `filter`/`nat`/`mangle`/`raw` tersedia di kernel)
- Web server kecil, MQTT (`mosquitto`), bot, cron job, script Python/Node/Go/Rust
- Uptime monitor, Home Assistant **Core** di venv (berat untuk 1 GB, pakai seperlunya)

Tidak bisa: Docker/Podman/LXC (kernel tanpa overlayfs dan namespace), App Store CasaOS/Umbrel/1Panel
(semuanya container), apa pun yang butuh GPU atau HDMI. Aplikasi yang hanya menyediakan unit systemd
butuh init script sysvinit (contoh: `/etc/init.d/beszel-hub`).

Program yang membuka socket sebagai user non-root harus anggota grup `aid_inet` (3003): kernel
Android menolak socket dari user lain (`Permission denied`). Untuk service sendiri:
`useradd --system --gid aid_inet <nama>` atau `usermod -aG aid_inet <user>`.

## Keamanan

- Kernel 3.4 (2020) **tidak bisa diperbarui** dan punya celah keamanan yang diketahui. Jangan buka
  port box ke internet (port forwarding). Untuk akses dari luar, pakai VPN (Tailscale/WireGuard).
- Paket Debian tetap mendapat update keamanan sampai akhir masa dukungan bookworm: jalankan
  `apt upgrade` rutin.
- Dashboard monitoring tanpa HTTPS: pakai hanya di LAN, atau lewat VPN.
