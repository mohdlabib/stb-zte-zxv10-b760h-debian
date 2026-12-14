#!/usr/bin/env python3
"""
b760h.py - backup / flash helper for the ZTE ZXV10 B760H, built on mtkclient (USB, BROM/preloader).

Works on Windows and Linux. Only the Python standard library is needed here; mtkclient itself is
installed into a private virtualenv (.tools/venv) by "setup".

    python tools/b760h.py setup                 install pinned mtkclient into .tools/venv
    python tools/b760h.py doctor                check python, mtkclient, WinUSB driver (Windows)
    python tools/b760h.py backup                full eMMC dump + per-partition split + checks
    python tools/b760h.py split  <emmc.bin>     split an existing dump using device/scatter.txt
    python tools/b760h.py build-boot            input/boot.img + out/initramfs -> out/boot-debian.img
    python tools/b760h.py flash-boot <img>      write a boot image to BOOTIMG (needs a backup)
    python tools/b760h.py restore-boot [img]    write the backed-up stock BOOTIMG back
    python tools/b760h.py partitions            print the partition map

Connection (every mtkclient session): start the command first, then plug the USB A-to-A cable
into the B760H with its power adapter UNPLUGGED, then plug the power adapter in.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import mtkimg  # noqa: E402  (same directory)

SCATTER = ROOT / "device" / "scatter.txt"
VENV = ROOT / ".tools" / "venv"
BACKUP_DIR = ROOT / "backup"
MTKCLIENT_REPO = "https://github.com/bkerler/mtkclient"
MTKCLIENT_REF = "v2.1.4.1"
MTKCLIENT_DIR = ROOT / ".tools" / "mtkclient"
# CLI-only dependencies (the upstream requirements also pull PySide6 for the GUI, ~300 MB)
MTKCLIENT_DEPS = ["pyusb", "pycryptodome", "pycryptodomex", "colorama", "pyserial"]
ZADIG_HINT = ("bind WinUSB to USB ID 0E8D 2000 with Zadig (https://zadig.akeo.ie): "
              "Device > Create New Device, see docs/INSTALL.md")
IS_WINDOWS = platform.system() == "Windows"

# Partitions we refuse to write, ever: losing them bricks the box or its identity.
NEVER_WRITE = {"PRELOADER", "MBR", "EBR1", "EBR2", "PRO_INFO", "NVRAM", "SECCFG", "UBOOT", "PROTECT_F", "PROTECT_S"}


class B760HError(Exception):
    pass


@dataclass(frozen=True)
class Partition:
    name: str
    start: int
    size: int
    region: str

    @property
    def end(self) -> int:
        return self.start + self.size


def load_scatter(path: Path = SCATTER) -> dict[str, Partition]:
    parts: dict[str, Partition] = {}
    cur: dict[str, str] = {}

    def flush() -> None:
        if "partition_name" in cur:
            p = Partition(cur["partition_name"], int(cur["linear_start_addr"], 16),
                          int(cur["partition_size"], 16), cur.get("region", ""))
            parts[p.name] = p

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("- partition_index:"):
            flush()
            cur = {}
        m = re.match(r"^\s+(partition_name|linear_start_addr|partition_size|region):\s*(\S+)", line)
        if m:
            cur[m.group(1)] = m.group(2)
    flush()
    if "BOOTIMG" not in parts:
        raise B760HError(f"{path}: no BOOTIMG partition")
    return parts


# --------------------------------------------------------------------------- mtkclient wrapper
def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def mtk_executable() -> Path:
    script = MTKCLIENT_DIR / "mtk.py"
    if not script.exists() or not venv_python().exists():
        raise B760HError("mtkclient is not installed: run  python tools/b760h.py setup")
    return script


def run_mtk(args: list[str], dry_run: bool = False) -> None:
    cmd = [str(venv_python()), str(mtk_executable()), *args]
    if IS_WINDOWS and os.environ.get("B760H_USE_USBDK") != "1":
        # native WinUSB (bound with Zadig): UsbDk hangs on the short-lived B760H preloader
        cmd.insert(1, str(Path(__file__).with_name("mtk_winusb.py")))
    print("\n$ " + " ".join(cmd))
    print(">>> Now connect the B760H: USB A-to-A cable first (power adapter unplugged), then plug in power.")
    if dry_run:
        return
    rc = subprocess.call(cmd)
    if rc != 0:
        raise B760HError(f"mtkclient failed with exit code {rc}")


def replug_prompt(assume_yes: bool) -> None:
    msg = ("\nUnplug the B760H power adapter and the USB cable, wait 3 s, then press Enter "
           "(the next mtkclient session needs a fresh connection)...")
    if assume_yes:
        print(msg + " [--yes: continuing]")
        return
    input(msg)


# --------------------------------------------------------------------------- helpers
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_boot_partition(blob: bytes, what: str) -> mtkimg.BootImage:
    try:
        img = mtkimg.BootImage.parse(blob)
    except mtkimg.ImageError as exc:
        raise B760HError(f"{what}: not a valid B760H boot image ({exc})") from exc
    if img.zte_header is None:
        print(f"warning: {what} has no ZTE header (unexpected on a stock B760H)")
    return img


def latest_backup() -> Path | None:
    candidates = sorted(BACKUP_DIR.glob("*/partitions/BOOTIMG.bin"))
    return candidates[-1] if candidates else None


def split_dump(dump: Path, outdir: Path, parts: dict[str, Partition]) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    size = dump.stat().st_size
    sums = []
    with dump.open("rb") as f:
        for p in sorted(parts.values(), key=lambda x: x.start):
            if p.region != "EMMC_USER" or p.start >= size or p.start >= 0xFFFF0000:
                continue
            f.seek(p.start)
            data = f.read(min(p.size, size - p.start))
            target = outdir / f"{p.name}.bin"
            target.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            sums.append(f"{digest}  {target.name}")
            print(f"  {p.name:<10} 0x{p.start:09x} {len(data):>11} bytes")
    (outdir / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    # Validate the scatter against this very device: BOOTIMG and RECOVERY must hold boot images.
    for name in ("BOOTIMG", "RECOVERY"):
        blob = (outdir / f"{name}.bin").read_bytes()
        img = check_boot_partition(blob, name)
        kind = img.zte_header[4:8].decode(errors="replace") if img.zte_header else "-"
        print(f"  check {name}: OK (ZTE image type {kind!r})")
    mbr = (outdir / "MBR.bin").read_bytes()[:512]
    if mbr[510:512] != b"\x55\xaa":
        raise B760HError("MBR signature missing: the scatter layout does not match this device")
    print("  check MBR: OK")


# --------------------------------------------------------------------------- commands
def winusb_bound() -> bool:
    """True when a driver package matching the preloader (USB\\VID_0E8D&PID_2000) is in the store."""
    out = subprocess.run(["pnputil", "/enum-drivers", "/class", "USBDevice"], capture_output=True, text=True)
    return "VID_0E8D&PID_2000" in out.stdout.upper()


def cmd_setup(args: argparse.Namespace) -> int:
    if not VENV.exists():
        print(f"creating virtualenv {VENV}")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    if not MTKCLIENT_DIR.exists():
        subprocess.check_call(["git", "clone", "--depth", "1", "--branch", MTKCLIENT_REF,
                               MTKCLIENT_REPO, str(MTKCLIENT_DIR)])
    py = venv_python()
    subprocess.check_call([str(py), "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([str(py), "-m", "pip", "install", *MTKCLIENT_DEPS])
    subprocess.check_call([str(py), str(mtk_executable()), "--help"], stdout=subprocess.DEVNULL)
    print(f"\nmtkclient installed: {mtk_executable()}")
    if IS_WINDOWS and not winusb_bound():
        print(f"\nWinUSB driver for the preloader NOT found: {ZADIG_HINT}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True
    print(f"python   : {sys.version.split()[0]} ({sys.executable})")
    try:
        print(f"mtkclient: {mtk_executable()}")
    except B760HError as exc:
        print(f"mtkclient: MISSING - {exc}")
        ok = False
    if IS_WINDOWS:
        if winusb_bound():
            print("WinUSB   : driver package for 0E8D:2000 installed")
        else:
            print(f"WinUSB   : MISSING - {ZADIG_HINT}")
            ok = False
    parts = load_scatter()
    print(f"scatter  : {len(parts)} partitions, BOOTIMG @ 0x{parts['BOOTIMG'].start:x} size 0x{parts['BOOTIMG'].size:x}")
    b = latest_backup()
    print(f"backup   : {b if b else 'none yet (run: python tools/b760h.py backup)'}")
    return 0 if ok else 1


def cmd_partitions(args: argparse.Namespace) -> int:
    for p in sorted(load_scatter().values(), key=lambda x: x.start):
        flag = " (never written by this tool)" if p.name in NEVER_WRITE else ""
        print(f"{p.name:<10} start 0x{p.start:09x} size 0x{p.size:09x} ({p.size / 2**20:8.1f} MiB) {p.region}{flag}")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    parts = load_scatter()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = Path(args.out) if args.out else BACKUP_DIR / stamp
    outdir.mkdir(parents=True, exist_ok=True)
    dump = outdir / "emmc_user.bin"
    free = shutil.disk_usage(outdir).free
    if free < 9 * 2**30:
        raise B760HError(f"need ~9 GiB free in {outdir} (dump + split), only {free / 2**30:.1f} GiB")
    print(f"Full eMMC backup into {outdir} (about 3.7 GiB; can take 10-30 minutes).")
    # rf reads "internal flash" (IoT MT6261 only) through the preloader first; on MT8127 that
    # leaves the preloader wedged and the DA upload fails with USBError(5)
    run_mtk(["rf", str(dump), "--disable_internal_flash"], args.dry_run)
    if args.dry_run:
        return 0
    # mtkclient exits 0 on some connection errors: check the result instead
    if not dump.exists() or dump.stat().st_size < 1 << 30:
        raise B760HError(f"mtkclient produced no full dump ({dump}); see its output above")
    print("\nsplitting dump per partition:")
    split_dump(dump, outdir / "partitions", parts)
    (outdir / "emmc_user.sha256").write_text(f"{sha256_file(dump)}  emmc_user.bin\n", encoding="utf-8")
    if args.preloader:
        replug_prompt(args.yes)
        run_mtk(["r", "preloader", str(outdir / "preloader_boot1.bin"), "--parttype=boot1"])
    input_boot = ROOT / "input" / "boot.img"
    input_boot.parent.mkdir(exist_ok=True)
    shutil.copyfile(outdir / "partitions" / "BOOTIMG.bin", input_boot)
    print(f"\nBackup complete: {outdir}\nStock boot image copied to {input_boot} (used by the build).")
    print("Keep this backup safe (copy it off this PC too): it contains NVRAM/ZTECFG unique to your box.")
    return 0


def cmd_split(args: argparse.Namespace) -> int:
    dump = Path(args.dump)
    split_dump(dump, Path(args.out) if args.out else dump.parent / "partitions", load_scatter())
    return 0


def cmd_build_boot(args: argparse.Namespace) -> int:
    stock = Path(args.stock)
    overlay = Path(args.overlay)
    out = Path(args.out)
    if not stock.exists():
        raise B760HError(f"{stock} not found: run 'backup' first (it copies your BOOTIMG there)")
    for rel in ("init", "boot.conf", "bin/busybox", "bin/ztebw"):
        if not (overlay / rel).is_file():
            raise B760HError(f"{overlay / rel} missing: run the Docker build first (scripts/build.sh)")
    stock_blob = stock.read_bytes()
    img = check_boot_partition(stock_blob, str(stock))
    stock_names = {e.name for e in mtkimg.cpio_read(mtkimg.mtk_unwrap(img.ramdisk)[1])}
    if "init.stock" in stock_names or "b760h/bin/busybox" in stock_names:
        raise B760HError(f"{stock} already contains the dual-boot ramdisk; use the STOCK image")
    ramdisk, _log = mtkimg.build_ramdisk(img.ramdisk, overlay, ROOT / "initramfs" / "manifest.txt")
    img.ramdisk = ramdisk
    blob = img.build()
    part = load_scatter()["BOOTIMG"]
    if len(blob) > part.size:
        raise B760HError(f"boot image is {len(blob)} bytes, BOOTIMG holds {part.size}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob + b"\x00" * (part.size - len(blob)))
    check_boot_partition(out.read_bytes(), str(out))
    shutil.copyfile(stock, out.with_name("boot-stock.img"))
    print(f"wrote {out} ({len(blob)} bytes used of {part.size}), sha256 {sha256_file(out)}")
    return 0


def _write_boot(image: Path, args: argparse.Namespace, require_backup: bool) -> int:
    part = load_scatter()["BOOTIMG"]
    blob = image.read_bytes()
    check_boot_partition(blob, str(image))
    if len(blob) > part.size:
        raise B760HError(f"{image} is {len(blob)} bytes, BOOTIMG holds {part.size}")
    if require_backup and not args.i_have_a_backup:
        b = latest_backup()
        if b is None:
            raise B760HError("no backup found in backup/: run 'backup' first (or pass --i-have-a-backup)")
        print(f"backup found: {b}")
    padded = image.with_suffix(image.suffix + ".padded")
    padded.write_bytes(blob + b"\x00" * (part.size - len(blob)))
    print(f"Writing {image.name} to BOOTIMG (0x{part.start:x}, 0x{part.size:x} bytes), sha256 {sha256_file(padded)}")
    if not args.yes and not args.dry_run:
        if input("Type FLASH to continue: ").strip() != "FLASH":
            print("aborted")
            return 1
    try:
        run_mtk(["wo", hex(part.start), hex(part.size), str(padded)], args.dry_run)
        if args.verify and not args.dry_run:
            replug_prompt(args.yes)
            readback = padded.with_suffix(".readback")
            run_mtk(["ro", hex(part.start), hex(part.size), str(readback)])
            if sha256_file(readback) != sha256_file(padded):
                raise B760HError("VERIFY FAILED: read-back differs from the written image. Restore the stock boot!")
            readback.unlink()
            print("verify: OK")
    finally:
        padded.unlink(missing_ok=True)
    print("\nDone. Unplug USB, power-cycle the box.")
    return 0


def cmd_flash_boot(args: argparse.Namespace) -> int:
    return _write_boot(Path(args.image), args, require_backup=True)


def cmd_restore_boot(args: argparse.Namespace) -> int:
    image = Path(args.image) if args.image else latest_backup()
    if image is None:
        raise B760HError("no backup/*/partitions/BOOTIMG.bin found; pass the image path explicitly")
    print(f"restoring stock boot image from {image}")
    return _write_boot(image, args, require_backup=False)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="print mtkclient commands without running them")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup").set_defaults(fn=cmd_setup)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("partitions").set_defaults(fn=cmd_partitions)
    s = sub.add_parser("backup")
    s.add_argument("--out", help="output directory (default backup/<timestamp>)")
    s.add_argument("--preloader", action="store_true", help="also read the preloader from eMMC boot1")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("split"); s.add_argument("dump"); s.add_argument("--out"); s.set_defaults(fn=cmd_split)
    s = sub.add_parser("build-boot")
    s.add_argument("--stock", default=str(ROOT / "input" / "boot.img"), help="stock BOOTIMG backup")
    s.add_argument("--overlay", default=str(ROOT / "out" / "initramfs"), help="ramdisk overlay from the build")
    s.add_argument("--out", default=str(ROOT / "out" / "boot-debian.img"))
    s.set_defaults(fn=cmd_build_boot)
    for name, fn in (("flash-boot", cmd_flash_boot), ("restore-boot", cmd_restore_boot)):
        s = sub.add_parser(name)
        s.add_argument("image", nargs="?" if name == "restore-boot" else None)
        s.add_argument("--verify", action="store_true", help="read BOOTIMG back and compare (second session)")
        s.add_argument("--i-have-a-backup", action="store_true", help="skip the backup check")
        s.set_defaults(fn=fn)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (B760HError, mtkimg.ImageError, OSError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
