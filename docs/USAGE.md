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
| Node.js 22 + PM2 | Teruji | `b760h-node install`, auto-start saat boot |
| Resize root ke seluruh microSD | Teruji | Otomatis saat boot pertama |
| Wi-Fi 2,4 + 5,8 GHz, failover LAN ke Wi-Fi | Teruji | `b760h-net wifi-add SSID`, butuh partisi Android stok; failover diuji dengan `ip link set eth0 down` (lihat di bawah) |
| Nama lokal `kostserv.local` (mDNS) | Teruji | avahi tanpa D-Bus, ±1,5 MB RAM |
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

## Node.js dan PM2

```sh
b760h-node install     # Node.js 22 LTS + npm + PM2 + rotasi log, auto-start saat boot
b760h-node status      # versi + daftar app PM2
```

Node 22 LTS adalah versi terakhir yang punya build resmi ARMv7 (Node 24 ke atas sudah tidak), dan
sudah diuji jalan di kernel 3.4. Pakai PM2 seperti biasa:

```sh
cd /opt/apps/myapp && npm ci --omit=dev
pm2 start server.js --name myapp     # atau: pm2 start ecosystem.config.js
pm2 save                             # WAJIB: daftar inilah yang dipulihkan saat boot
pm2 ls / pm2 logs myapp / pm2 monit
```

- Auto-start lewat `/etc/init.d/pm2-root` (`pm2 resurrect`, output di `/var/log/pm2-root.log`).
  `pm2 startup` tidak dipakai, karena template sysvinit-nya butuh `chkconfig` (RHEL).
- Log app di `/root/.pm2/logs`, dirotasi `logrotate` tiap jam (5 MB per file, 3 arsip, gzip).
  Modul `pm2-logrotate` sengaja tidak dipakai: ia proses node ±40 MB yang jalan terus.
- `pm2 delete NAMA && pm2 save` saat menghapus app. Tanpa `pm2 save`, app lama ikut dipulihkan saat
  boot dan bisa crash-loop (CPU penuh) kalau foldernya sudah dihapus.
- RAM: daemon PM2 ±50 MB, ditambah RAM tiap app. Pakai
  `--max-memory-restart 200M` supaya app yang bocor memori di-restart sebelum RAM habis.
- Mode cluster (`-i`) boleh, tapi CPU hanya 4 core A7: `-i 2` biasanya cukup.
- App yang dijalankan sebagai user non-root harus anggota grup `aid_inet` (lihat di bawah).
- Modul native (`bcrypt`, `sqlite3`, `sharp`): `apt install build-essential python3` dulu bila npm
  harus mengompilasi; `sharp` tidak punya build armv7, ganti `jimp` atau proses gambar di tempat lain.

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

## Jaringan: LAN + Wi-Fi (failover)

Kabel LAN tetap jalur utama. Wi-Fi tersambung terus sebagai cadangan. Bila kabel dicabut atau
putus, dalam ±6 detik lalu lintas (termasuk Cloudflare Tunnel) pindah ke Wi-Fi, dan kembali ke
LAN saat kabel dipasang lagi.

```sh
b760h-net wifi-add NAMA_SSID 20      # minta passphrase; prioritas lebih tinggi dipilih dulu
b760h-net wifi-add NAMA_SSID_LAIN 10 # tambah jaringan cadangan
/etc/init.d/b760h-net restart
b760h-net status                     # uplink aktif (lan/wifi), IP, SSID, sinyal, bitrate
cat /run/b760h-net/mode              # lan | wifi | offline (untuk skrip lain)
```

- **Band**: radio MT8127 menerima 2,4 GHz dan 5,8 GHz (kanal 149–165). Kanal 5 GHz baru aktif
  setelah negara regulasi diset (`COUNTRY=ID` di `/etc/default/b760h-net`, sudah default). Kanal
  5,2 GHz (36–48) tetap nonaktif di driver.
- **Alamat**: LAN dan Wi-Fi masing-masing dapat IP dari DHCP router (mis. `.32` dan `.10`). Keduanya
  bisa dipakai untuk SSH/web; balasan dari IP Wi-Fi selalu keluar lewat Wi-Fi (policy routing
  tabel 102).
- **Password Wi-Fi** hanya disimpan sebagai hash PSK di
  `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf` (mode 0600), tidak pernah ada di repo.
- **Monitoring**: Beszel otomatis menampilkan tabel Wi-Fi (SSID dan sinyal) serta grafik trafik per
  interface (`eth0`, `wlan0`). Interface yang trafiknya berjalan adalah jalur aktif. Status persisnya
  ada di `b760h-net status` dan log `/var/log/b760h-net.log`.
- Cara kerja radio (helper Android `wmt_loader` / `6620_launcher` dari partisi system stok) ada di
  komentar `b760h-wifi`. Tanpa partisi Android stok, Wi-Fi tidak bisa dinyalakan.

### Nama lokal: `kostserv.local`

avahi (mDNS) mengumumkan `kostserv.local` dengan IP jalur yang sedang aktif. Perangkat di jaringan
yang sama bisa membuka `http://kostserv.local`. Nama diatur lewat `MDNS_NAME` di
`/etc/default/b760h-net`.

- Jalan di Windows 10/11, macOS, iOS, dan Linux dengan `nss-mdns`. Di Windows, profil jaringan Wi-Fi
  harus **Private**: profil Public memblokir mDNS.
- Android sering tidak mendukung `.local` di browser. Pakai IP atau domain tunnel.
- Domain sungguhan seperti `kost-serv.id` harus dibeli dan diatur di DNS publik. Domain tunnel
  (`kostserv.taro.web.id`) sudah bisa dibuka dari mana saja, termasuk dari Wi-Fi yang sama.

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

Tidak bisa: Docker/Podman/LXC (kernel tanpa overlayfs dan namespace), CasaOS/Umbrel/1Panel
(App Store-nya container), apa pun yang butuh GPU atau HDMI. Aplikasi yang hanya menyediakan unit systemd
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
