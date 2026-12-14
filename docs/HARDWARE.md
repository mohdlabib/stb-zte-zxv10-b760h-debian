# Hardware ZTE ZXV10 B760H

| Item | Nilai |
| --- | --- |
| SoC | MediaTek MT8127 (`/proc/cpuinfo`: `Hardware: MT8685`), 4× Cortex-A7 (`CPU part 0xc07`), VFPv4, NEON, idiv |
| RAM | 1 GB |
| eMMC | 4 GB (`mmcblk0`, 3,62 GiB) + boot0/boot1 masing-masing 4 MiB |
| Jaringan | Ethernet 10/100 (`star_eth`), Wi-Fi MediaTek combo (driver WMT) |
| Port | HDMI, AV, SPDIF, 2× USB 2.0, RJ45, slot microSD (`mmcblk1`), DC 12 V 1 A |
| Firmware stok | Android 4.4.2, kernel 3.4.67, `ro.product.name=B760H`, `ro.build.display.id=V73411318.1024` |
| Serial | `ttyMT0` 115200 8N1 (pad UART di PCB), logic 3,3 V |

## Kernel cmdline (dari LK)

```
console=tty0 console=ttyMT0,115200n1 root=/dev/ram mac=90:D8:F3:xx:xx:xx lcm=1-cpt_clap070wp03xg_lvds
fps=6500 vram=32505856 boardtype=1 boot_revision=V0016 safe_kernel=V734044 2017-03-04
printk.disable_uart=1 boot_reason=0 androidboot.serialno=0123456789ABCDEF hdmi_res=2 cvbs_res=0
```

## Layout eMMC

Sumber: `device/scatter.txt` (offset byte, area user eMMC). Cek dengan `python tools/b760h.py partitions`.

| Partisi | Offset | Ukuran | Linux | Isi |
| --- | --- | --- | --- | --- |
| PRELOADER | boot1 | 256 KiB | mmcblk0boot0 | preloader MediaTek |
| MBR / EBR1 | 0x0 / 0x80000 | 512 KiB | | tabel partisi |
| PRO_INFO, NVRAM | 0x100000, 0x400000 | 3 MiB, 5 MiB | | kalibrasi, MAC (unik) |
| ZTECFG | 0x900000 | 4 MiB | | config ZTE, counter safe-mode watchdog |
| PROTECT_F / S | 0xd00000 / 0x1700000 | 10 MiB | p2 / p3 | ext4 |
| SECCFG, UBOOT (LK) | 0x2100000, 0x2120000 | | | |
| **BOOTIMG** | **0x2180000** | **16 MiB** | | kernel + ramdisk (**satu-satunya yang diubah proyek ini**) |
| RECOVERY | 0x3180000 | 16 MiB | | image "safe" ZTE |
| SEC_RO, MISC, LOGO, EBR2, EXPDB, TEE1/2, KB, DKB | 0x4180000… | | p4 = sec_ro | |
| ANDROID (system) | 0x6180000 | 1 GiB | p5 | `/system` ext4 |
| CACHE | 0x46180000 | 1 GiB | p6 | `/cache` ext4 |
| USRDATA | 0x86180000 | 753 MiB | p7 | `/data` ext4 |
| FAT | 0xb5280000 | ±768 MiB | p8 | vfat internal storage |

## Fitur kernel yang relevan

- Tidak ada: `devtmpfs`, `exfat`, `binfmt_misc`, `autofs`, `fanotify`, `IKCONFIG`
- Ada: ext4, vfat, fuse, tmpfs, zram, loop, ipv6, iptables/NAT, cgroup v1, seccomp (mode 1), inotify, signalfd, timerfd, evdev, usb-storage, asix (USB-LAN)
