"""Unit tests for tools/mtkimg.py and tools/b760h.py (stdlib only, synthetic data, no device needed).

Run:  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import gzip
import stat
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import b760h  # noqa: E402
import mtkimg  # noqa: E402


def make_stock_ramdisk() -> bytes:
    entries = [
        mtkimg.CpioEntry("init", stat.S_IFREG | 0o750, b"\x7fELF-fake-android-init"),
        mtkimg.CpioEntry("init.rc", stat.S_IFREG | 0o750, b"on early-init\n"),
        mtkimg.CpioEntry("sbin", stat.S_IFDIR | 0o750, nlink=2),
        mtkimg.CpioEntry("sbin/ueventd", stat.S_IFLNK | 0o750, b"../init"),
        mtkimg.CpioEntry("dev", stat.S_IFDIR | 0o755, nlink=2),
    ]
    return mtkimg.mtk_wrap(gzip.compress(mtkimg.cpio_write(entries)), "ROOTFS")


def make_boot_image(ramdisk: bytes | None = None, zte: bool = True) -> bytes:
    kernel = mtkimg.mtk_wrap(b"\x00" * 0x24 + struct.pack("<I", 0x016F2818) + b"K" * 5000, "KERNEL")
    ramdisk = ramdisk if ramdisk is not None else make_stock_ramdisk()
    hdr = mtkimg.BootHeader(0, 0x10008000, 0, 0x11000000, 0, 0x10F00000, 0x10000100, 2048, 0, 0,
                            b"20181123.235335".ljust(16, b"\x00"), b"\x00" * 512, b"\x00" * 32, b"\x00" * 1024)
    zte_hdr = None
    if zte:
        z = bytearray(96)
        z[0:8] = b"\x55\x66\x77\x88norm"
        z[0x14:0x28] = b"V70962942 2018-11-23"
        zte_hdr = bytes(z)
    return mtkimg.BootImage(zte_hdr, hdr, kernel, ramdisk, b"").build()


class MtkImgTests(unittest.TestCase):
    def test_mtk_wrap_roundtrip(self):
        blob = mtkimg.mtk_wrap(b"payload", "ROOTFS")
        self.assertEqual(len(blob), 512 + 7)
        info, payload = mtkimg.mtk_unwrap(blob)
        self.assertEqual(payload, b"payload")
        self.assertEqual(info["name"], "ROOTFS")
        self.assertEqual(info["maddr"], 0xFFFFFFFF)

    def test_cpio_roundtrip_keeps_modes_links_and_nodes(self):
        entries = [
            mtkimg.CpioEntry("a", stat.S_IFREG | 0o755, b"#!/bin/sh\n"),
            mtkimg.CpioEntry("l", stat.S_IFLNK | 0o777, b"a"),
            mtkimg.CpioEntry("dev/console", stat.S_IFCHR | 0o600, rdevmajor=5, rdevminor=1),
        ]
        back = {e.name: e for e in mtkimg.cpio_read(mtkimg.cpio_write(entries))}
        self.assertEqual(back["a"].data, b"#!/bin/sh\n")
        self.assertEqual(stat.S_IMODE(back["a"].mode), 0o755)
        self.assertTrue(stat.S_ISLNK(back["l"].mode))
        self.assertEqual((back["dev/console"].rdevmajor, back["dev/console"].rdevminor), (5, 1))

    def test_boot_image_parse_build_roundtrip(self):
        blob = make_boot_image()
        img = mtkimg.BootImage.parse(blob)
        self.assertIsNotNone(img.zte_header)
        self.assertEqual(img.build(), blob)
        # payload length field (big endian at 0x44) covers the Android image
        self.assertEqual(struct.unpack_from(">I", blob, 0x44)[0], len(blob) - 96)

    def test_parse_rejects_garbage(self):
        with self.assertRaises(mtkimg.ImageError):
            mtkimg.BootImage.parse(b"\x00" * 8192)

    def test_unpack_repack_identity(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td, "boot.img")
            blob = make_boot_image()
            src.write_bytes(blob + b"\x00" * (0x1000000 - len(blob)))
            self.assertEqual(mtkimg.main(["unpack", str(src), str(Path(td, "u"))]), 0)
            out = Path(td, "re.img")
            self.assertEqual(mtkimg.main(["repack", str(Path(td, "u")), str(out), "--pad"]), 0)
            self.assertEqual(out.read_bytes(), src.read_bytes())

    def test_mkramdisk_applies_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            ov = Path(td, "ov")
            (ov / "bin").mkdir(parents=True)
            (ov / "init").write_bytes(b"#!/b760h/bin/busybox sh\r\necho hi\r\n")
            (ov / "bin" / "busybox").write_bytes(b"\x7fELF-bb")
            (ov / "bin" / "ztebw").write_bytes(b"\x7fELF-ztebw")
            (ov / "boot.conf").write_text("BOOT_ORDER=sdcard\n")
            blob, _log = mtkimg.build_ramdisk(make_stock_ramdisk(), ov, ROOT / "initramfs" / "manifest.txt")
            info, payload = mtkimg.mtk_unwrap(blob)
            self.assertEqual(info["name"], "ROOTFS")
            e = {x.name: x for x in mtkimg.cpio_read(payload)}
            self.assertEqual(e["init.stock"].data, b"\x7fELF-fake-android-init")
            self.assertEqual(e["init"].data, b"#!/b760h/bin/busybox sh\necho hi\n", "CRLF must be stripped")
            self.assertEqual(stat.S_IMODE(e["init"].mode), 0o750)
            self.assertEqual(e["sbin/ueventd"].data, b"../init", "stock symlink must survive")
            self.assertTrue(stat.S_ISCHR(e["dev/console"].mode))
            self.assertIn("b760h/bin/ztebw", e)
            self.assertIn("newroot", e)

    def test_repack_rejects_oversized_image(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td, "boot.img")
            src.write_bytes(make_boot_image())
            mtkimg.main(["unpack", str(src), str(Path(td, "u"))])
            big = Path(td, "big.gz")
            big.write_bytes(b"\x01" * 0x1000000)
            rc = mtkimg.main(["repack", str(Path(td, "u")), str(Path(td, "o.img")), "--ramdisk", str(big)])
            self.assertEqual(rc, 1)


class B760HToolTests(unittest.TestCase):
    def test_scatter_layout(self):
        parts = b760h.load_scatter()
        self.assertEqual(parts["BOOTIMG"].start, 0x2180000)
        self.assertEqual(parts["BOOTIMG"].size, 0x1000000)
        self.assertEqual(parts["USRDATA"].start, 0x86180000)
        user = sorted((p for p in parts.values() if p.region == "EMMC_USER" and p.start < 0xFFFF0000),
                      key=lambda p: p.start)
        for a, b in zip(user, user[1:]):
            self.assertLessEqual(a.end, b.start, f"{a.name} overlaps {b.name}")
        self.assertTrue(b760h.NEVER_WRITE.isdisjoint({"BOOTIMG", "RECOVERY"}))

    def test_split_dump_validates_layout(self):
        parts = b760h.load_scatter()
        with tempfile.TemporaryDirectory() as td:
            dump = Path(td, "emmc_user.bin")
            end = parts["LOGO"].start  # enough to cover MBR..MISC
            with dump.open("wb") as f:
                f.truncate(end)
                f.seek(510); f.write(b"\x55\xaa")
                for name in ("BOOTIMG", "RECOVERY"):
                    f.seek(parts[name].start); f.write(make_boot_image())
            b760h.split_dump(dump, Path(td, "p"), parts)
            self.assertTrue(Path(td, "p", "BOOTIMG.bin").exists())
            self.assertIn("BOOTIMG.bin", Path(td, "p", "SHA256SUMS").read_text())

    def test_build_boot_from_overlay_and_refuses_double_wrap(self):
        with tempfile.TemporaryDirectory() as td:
            stock = Path(td, "boot.img")
            stock.write_bytes(make_boot_image())
            ov = Path(td, "initramfs")
            (ov / "bin").mkdir(parents=True)
            for rel, data in (("init", b"#!/b760h/bin/busybox sh\n"), ("boot.conf", b"X=1\n"),
                              ("bin/busybox", b"\x7fELF"), ("bin/ztebw", b"\x7fELF")):
                (ov / rel).write_bytes(data)
            out = Path(td, "out", "boot-debian.img")
            argv = ["build-boot", "--stock", str(stock), "--overlay", str(ov), "--out", str(out)]
            self.assertEqual(b760h.main(argv), 0)
            self.assertEqual(out.stat().st_size, 0x1000000)
            img = mtkimg.BootImage.parse(out.read_bytes())
            names = {e.name for e in mtkimg.cpio_read(mtkimg.mtk_unwrap(img.ramdisk)[1])}
            self.assertTrue({"init", "init.stock", "b760h/bin/ztebw"} <= names)
            # feeding the result back as "stock" must be refused
            argv2 = ["build-boot", "--stock", str(out), "--overlay", str(ov), "--out", str(Path(td, "x.img"))]
            self.assertEqual(b760h.main(argv2), 1)

    def test_split_dump_detects_wrong_layout(self):
        parts = b760h.load_scatter()
        with tempfile.TemporaryDirectory() as td:
            dump = Path(td, "emmc_user.bin")
            with dump.open("wb") as f:
                f.truncate(parts["LOGO"].start)
            with self.assertRaises(b760h.B760HError):
                b760h.split_dump(dump, Path(td, "p"), parts)


if __name__ == "__main__":
    unittest.main()
