# Reverse engineering notes

All addresses refer to the stock kernel `Linux 3.4.67 #1 SMP PREEMPT Wed Jun 7 18:15:22 HKT 2017`
(boot image `V70962942 2018-11-23`). The kernel image is decompressed from the zImage (XZ payload at file
offset 15156) and loaded at virtual address `0xc0008000`. "off" = offset in the decompressed `Image`.

## 1. The 6-minute reboot ("STB Monitor")

Upstream reported that the box always rebooted about 360 s after boot unless the Android app
`com.stbmc.maincontrol` was running:

```
<4>[  363.812166] kernel don't receive ztebw's message
<4>[  363.812206] monitor: received netlink message:timeout
<1>[  363.812297] _____137 > do_monitor [monitor timeout] set_fs_safe_mode
<4>[  363.812323] ALERT: normmode rootfs fs is destroyed !
```

### Kernel side

Module init (off `0xadf360`):

```
ldr r0, =<monitor wq>       ; create_workqueue / timer setup
...
mov r1, #0x11               ; unit = 17
mov r2, #0                  ; groups
ldr r0, =init_net
ldr r3, =monitor_input      ; 0xc044ecac
bl  netlink_kernel_create   ; netlink_kernel_create(&init_net, 17, 0, monitor_input, NULL, NULL)
...
"<1>Error creating socket.\n" / "STB Monitor %s Start: %d seconds\n"
```

The init also sets `state->armed = 1`.

`monitor_input` (off `0x446cac`):

```c
payload = NLMSG_DATA(skb->data);
printk("%s: received netlink message:%s\n", "monitor", payload);
if (strncmp(payload, "timeout", 7) == 0) {        // sent by the kernel's own timer path
        state->expired = 1; del_timer(); queue_work(...);   // -> set_fs_safe_mode + reboot
        return;
}
if (state->armed == 1) { del_timer(&state->timer); state->armed = 0; }   // <-- ANY other message disarms
if (strncmp(payload, "cancel", 6) == 0) { printk("monitor: be canceled.\n"); return; }
printk("monitor:reply\n");
skb = alloc_skb(...); nlmsg_put(skb, 0, 0, NLMSG_DONE, 5, 0);
memcpy(NLMSG_DATA(nlh), "reply", 5);
netlink_unicast(sock, skb, nlh_in->nlmsg_pid, MSG_DONTWAIT);
```

When the timer expires, the kernel writes `SafeErrCode=` / `MonitorFailedNum=` into the ZTECFG
config filesystem ("ALERT:File system panic, system will enter safemode..."). Repeated failures make
LK boot the **safe** (recovery) image. That is one more reason to back up ZTECFG before experimenting.

### User-space side (stock)

`/system/lib/libCrashRestore.so` (loaded by `com.stbmc.maincontrol`) contains the strings
`can not create a netlink socket`, `ztebw ok`, `Send message : %s`, `Received message: %s`,
`===== shake hands with kernal success`. It opens the netlink socket, sends `"ztebw ok"` and waits
for `"reply"`.

### Our replacement

[`src/ztebw/ztebw.c`](../src/ztebw/ztebw.c) does the same handshake:
`socket(AF_NETLINK, SOCK_RAW, 17)`, bind with `nl_pid = getpid()`, then send
`nlmsghdr{len, type 0, seq 1, pid}` + `"ztebw ok\0"` to `nl_pid 0`, and expect `"reply"`.

It runs twice: once in the boot ramdisk right before `switch_root`, and again from `/etc/init.d/b760h-early`.

## 2. Boot partition format

```
0x000  ZTE header, 96 bytes
       +0x00  55 66 77 88            magic
       +0x04  "norm" | "safe"        image type (BOOTIMG = norm, RECOVERY = safe)
       +0x14  "V70962942 2018-11-23" version string
       +0x44  u32 big-endian         length of the following Android image
       +0x48  01 03 01 01            ?
       +0x4c  20 bytes               signature/digest (not MD5/SHA-1/SHA-256 of the payload)
0x060  Android boot image v0 (page 2048), kernel @0x10008000, ramdisk @0x11000000, tags @0x10000100
       kernel  = MediaTek part header (512 B, magic 0x58881688, "KERNEL") + zImage
       ramdisk = MediaTek part header (512 B, magic 0x58881688, "ROOTFS") + gzip newc cpio
```

LK does **not** check the ZTE signature. Upstream's commit `52e28e2` ("proof no sign check") booted a modified
zImage behind the unmodified header. `tools/mtkimg.py` keeps the stock header and only refreshes the
length field. An unmodified unpack/repack reproduces the stock partition byte-for-byte (unit-tested).

## 3. Kernel facts that shape the userland

| Fact | Consequence |
| --- | --- |
| No `devtmpfs` | Ramdisk builds `/dev` from `/sys/dev/{char,block}/*/uevent`. Debian uses busybox `mdev` as hotplug helper. |
| Linux 3.4 (no cgroup2, no `BLKPG_RESIZE_PARTITION`, ...) | sysvinit instead of systemd. SD partition growth needs a reboot. |
| `CONFIG_ANDROID_PARANOID_NETWORK` | Only gids 3003/3004 may open sockets (raw/ICMP even for root without 3004). `_apt`, `_chrony` and `beszel` get primary group `aid_inet`; root joins `aid_inet,aid_net_raw`. |
| No seccomp filter support | chrony runs with `-F 0` |
| No overlayfs, no namespaces, cgroup v1 cpu/cpuacct/memory only | No Docker/LXC |
| ext4 without `metadata_csum`/`64bit`/`orphan_file` support | `mkfs.ext4 -O ^metadata_csum,^metadata_csum_seed,^64bit,^orphan_file` |
| No exFAT driver | SD root must be ext4 |
| `star_eth` built in; LK passes `mac=FF:FF:FF:FF:FF:FF`, the kernel then picks a random MAC | `b760h-early` keeps the first boot's MAC in `/etc/b760h/eth0.mac` |
| `boot_reason=` on the cmdline (MediaTek RGU) | Logged per boot to `/var/log/b760h-boot.log` |
| `printk.disable_uart=1` | Ramdisk writes `1` to `/proc/mtprintk` (when `SERIAL_DEBUG=1`) |
| Stock ramdisk: `sbin/ueventd -> ../init` | The Android fallback must move `/init.stock` back to `/init` before `exec` |

## Reproducing

```bash
python tools/mtkimg.py unpack backup/<ts>/partitions/BOOTIMG.bin /tmp/boot
python - <<'EOF'
import lzma; z=open('/tmp/boot/kernel.zImage','rb').read()
i=z.find(b'\xfd7zXZ', 15000); open('/tmp/Image','wb').write(lzma.LZMADecompressor().decompress(z[i:]))
EOF
# then disassemble around the xrefs of "STB Monitor %s Start" with capstone (ARM mode)
```
