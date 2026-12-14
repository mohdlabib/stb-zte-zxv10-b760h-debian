# Troubleshooting

## mtkclient tidak mendeteksi box

- Windows: pastikan driver WinUSB dari Zadig terpasang (`python tools\b760h.py doctor`). Di Device Manager harus muncul
  perangkat `MT65xx Preloader` (`0E8D:2000`) sekitar 2,5 detik setelah listrik dicolok.
- Pesan mtkclient `Please disconnect, start mtkclient and reconnect` berarti preloader masih tertahan dari
  sesi sebelumnya: cabut listrik **dan** kabel USB sampai lampu mati, baru ulangi.
- Urutannya: **perintah dulu → kabel USB → baru listrik**. Kalau listrik sudah tercolok sebelumnya, box langsung boot normal.
- Coba port USB STB yang satunya, dan pakai kabel A-to-A yang pendek dan bagus.
- Kalau mode BROM tidak muncul: beberapa unit butuh tombol reset di lubang belakang ditahan saat listrik dicolok.

## Box tetap boot Android padahal SD Debian terpasang

Ramdisk jatuh ke Android kalau:
1. Kartu tidak terbaca dalam `SD_WAIT` detik (default 10). Coba kartu lain.
2. Label partisi bukan `B760H_ROOT`. Penyebabnya biasanya kartu ditulis dengan tool yang salah atau image diubah.
3. `/etc/b760h-release` atau `/sbin/init` tidak ada di kartu.
4. Ada file `/etc/b760h/boot-android-once` (dibuat oleh `b760h-reboot android`).

Log ramdisk masuk ke kernel log (`b760h-init: ...`). Untuk membacanya dari Android stok: `adb shell dmesg | grep b760h`.
Atau pakai USB-TTL di `ttyMT0` (115200).

## Box reboot sendiri setelah ±6 menit

Itu watchdog ZTE. Cek di Debian:

```
dmesg | grep -iE 'monitor|ztebw'
ztebw            # harus mencetak: kernel replied "reply"
```

Kalau `ztebw` exit code 2, berarti kernel box Anda tidak punya unit netlink 17. Kemungkinan firmware-nya berbeda,
jadi laporkan output `dmesg`.

## Tidak bisa SSH

- Kabel langsung ke laptop: set IP laptop `192.168.2.1/24` (tanpa gateway), lalu `ping 192.168.2.2`.
- Di router: hostname `b760h`. MAC diambil dari cmdline LK (`mac=`), sama dengan MAC Android.
- Host key dropbear dibuat saat koneksi pertama (`-R`), jadi koneksi pertama butuh beberapa detik lebih lama.
- `B760H_SSH_PASSWORD_AUTH=no` mematikan login password. Pastikan `config/authorized_keys` berisi key Anda saat build.

## Waktu sistem salah / apt gagal TLS

Box tidak punya RTC berbaterai. chrony menyinkronkan waktu setelah jaringan naik, dan fake-hwclock menyimpan waktu terakhir.
Paksa sinkron: `chronyc makestep`.

## Mengembalikan semuanya

```powershell
python tools\b760h.py restore-boot            # BOOTIMG stok dari backup terbaru
```

Kalau box tidak bisa boot sama sekali, mode download BROM ada di ROM chip dan tetap bisa dipakai.
Ulangi `restore-boot` dengan urutan sambung yang sama.
