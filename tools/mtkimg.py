#!/usr/bin/env python3
"""
mtkimg.py - Inspect, unpack and repack ZTE/MediaTek boot images (ZTE ZXV10 B760H).

Image layout on the BOOTIMG partition of the B760H (MT8127/MT8685):

    +--------------------------+  offset 0
    | ZTE header (96 bytes)    |  magic "Uf\\x77\\x88" + "norm"/"safe", version string,
    |                          |  big-endian payload length + signature (not verified by LK)
    +--------------------------+  offset 96
    | Android boot image v0    |  "ANDROID!" header, page_size 2048
    |   kernel  = MTK hdr+zImage    (MTK part header: magic 0x58881688, name "KERNEL")
    |   ramdisk = MTK hdr+cpio.gz   (MTK part header: magic 0x58881688, name "ROOTFS")
    +--------------------------+
    | padding up to 16 MiB     |
    +--------------------------+

The script only uses the Python standard library, so it runs on Windows, Linux and macOS.

Commands:
    info    <image>                      show every header
    unpack  <image> <outdir>             split image into parts + meta.json
    repack  <unpacked_dir> <out_image>   rebuild image (optionally with --ramdisk/--kernel)
    cpio-list <cpio[.gz]>                list entries of a newc cpio archive
    mkramdisk --base <stock_ramdisk> --overlay <dir> --manifest <file> --out <cpio.gz>
                                         merge an overlay into the stock Android ramdisk
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import stat
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

ZTE_HDR_SIZE = 96
ZTE_MAGIC = b"\x55\x66\x77\x88"
ANDROID_MAGIC = b"ANDROID!"
MTK_MAGIC = 0x58881688
MTK_HDR_SIZE = 512
BOOTIMG_PARTITION_SIZE = 0x1000000  # 16 MiB, from the B760H scatter file


class ImageError(Exception):
    """Raised for malformed or unsupported images."""


# --------------------------------------------------------------------------- MTK part header
def mtk_wrap(payload: bytes, name: str, maddr: int = 0xFFFFFFFF, mode: int | None = None) -> bytes:
    """Prefix payload with a 512-byte MediaTek partition header (same as MTK mkimage)."""
    hdr = bytearray(b"\xff" * MTK_HDR_SIZE)
    struct.pack_into("<II", hdr, 0, MTK_MAGIC, len(payload))
    name_b = name.encode("ascii")[:32]
    hdr[8:40] = name_b + b"\x00" * (32 - len(name_b))
    struct.pack_into("<I", hdr, 40, maddr)
    if mode is not None:
        struct.pack_into("<I", hdr, 44, mode)
    return bytes(hdr) + payload


def mtk_unwrap(blob: bytes) -> tuple[dict | None, bytes]:
    """Return (mtk_header_info, payload). Header info is None when blob has no MTK header."""
    if len(blob) >= MTK_HDR_SIZE and struct.unpack_from("<I", blob, 0)[0] == MTK_MAGIC:
        size = struct.unpack_from("<I", blob, 4)[0]
        name = blob[8:40].split(b"\x00", 1)[0].decode("ascii", "replace")
        maddr, mode = struct.unpack_from("<II", blob, 40)
        if MTK_HDR_SIZE + size > len(blob):
            raise ImageError(f"MTK header for {name!r} claims {size} bytes, only {len(blob) - MTK_HDR_SIZE} present")
        info = {"name": name, "maddr": maddr, "mode": None if mode == 0xFFFFFFFF else mode}
        return info, blob[MTK_HDR_SIZE:MTK_HDR_SIZE + size]
    return None, blob


# --------------------------------------------------------------------------- Android boot header v0
@dataclass
class BootHeader:
    kernel_size: int
    kernel_addr: int
    ramdisk_size: int
    ramdisk_addr: int
    second_size: int
    second_addr: int
    tags_addr: int
    page_size: int
    dt_size: int
    unused: int
    name: bytes
    cmdline: bytes
    id: bytes
    extra_cmdline: bytes

    FORMAT = "<8s10I16s512s32s1024s"
    SIZE = struct.calcsize(FORMAT)

    @classmethod
    def parse(cls, data: bytes, offset: int = 0) -> "BootHeader":
        fields = struct.unpack_from(cls.FORMAT, data, offset)
        if fields[0] != ANDROID_MAGIC:
            raise ImageError("ANDROID! magic not found")
        return cls(*fields[1:])

    def pack(self) -> bytes:
        return struct.pack(
            self.FORMAT, ANDROID_MAGIC, self.kernel_size, self.kernel_addr, self.ramdisk_size,
            self.ramdisk_addr, self.second_size, self.second_addr, self.tags_addr, self.page_size,
            self.dt_size, self.unused, self.name, self.cmdline, self.id, self.extra_cmdline,
        )


def _pages(size: int, page: int) -> int:
    return (size + page - 1) // page * page


def _pad(data: bytes, page: int) -> bytes:
    return data + b"\x00" * (_pages(len(data), page) - len(data))


@dataclass
class BootImage:
    zte_header: bytes | None
    header: BootHeader
    kernel: bytes   # including MTK header if present
    ramdisk: bytes  # including MTK header if present
    second: bytes
    trailing_size: int = 0
    meta: dict = field(default_factory=dict)

    @classmethod
    def parse(cls, data: bytes) -> "BootImage":
        zte = None
        start = data.find(ANDROID_MAGIC, 0, 4096)
        if start < 0:
            raise ImageError("no Android boot image found in the first 4 KiB (wrong partition/offset?)")
        if start == ZTE_HDR_SIZE and data[:4] == ZTE_MAGIC:
            zte = data[:ZTE_HDR_SIZE]
        elif start != 0:
            raise ImageError(f"unknown {start}-byte prefix before ANDROID! header")
        hdr = BootHeader.parse(data, start)
        page = hdr.page_size
        if page not in (2048, 4096):
            raise ImageError(f"unexpected page size {page}")
        k_off = start + page
        r_off = k_off + _pages(hdr.kernel_size, page)
        s_off = r_off + _pages(hdr.ramdisk_size, page)
        end = s_off + _pages(hdr.second_size, page)
        if end > len(data):
            raise ImageError("image truncated")
        return cls(
            zte_header=zte,
            header=hdr,
            kernel=data[k_off:k_off + hdr.kernel_size],
            ramdisk=data[r_off:r_off + hdr.ramdisk_size],
            second=data[s_off:s_off + hdr.second_size],
            trailing_size=len(data) - end,
        )

    def build(self) -> bytes:
        h = self.header
        h.kernel_size, h.ramdisk_size, h.second_size = len(self.kernel), len(self.ramdisk), len(self.second)
        # Same digest as AOSP mkbootimg (v0): sha1(kernel, ksize, ramdisk, rsize, second, ssize)
        sha = hashlib.sha1()
        for blob in (self.kernel, self.ramdisk, self.second):
            sha.update(blob)
            sha.update(struct.pack("<I", len(blob)))
        h.id = sha.digest().ljust(32, b"\x00")
        page = h.page_size
        body = _pad(h.pack(), page) + _pad(self.kernel, page) + _pad(self.ramdisk, page)
        if self.second:
            body += _pad(self.second, page)
        # LK on the B760H ignores the ZTE signature (proven by ndunks' "proof no sign check").
        # We keep the stock header byte-for-byte; only the payload length field is refreshed.
        prefix = b""
        if self.zte_header is not None:
            zte = bytearray(self.zte_header)
            struct.pack_into(">I", zte, 0x44, len(body))
            prefix = bytes(zte)
        return prefix + body


# --------------------------------------------------------------------------- newc cpio
@dataclass
class CpioEntry:
    name: str
    mode: int
    data: bytes = b""
    uid: int = 0
    gid: int = 0
    mtime: int = 0
    rdevmajor: int = 0
    rdevminor: int = 0
    nlink: int = 1


def _align4(n: int) -> int:
    return (n + 3) & ~3


def cpio_read(blob: bytes) -> list[CpioEntry]:
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    entries, pos = [], 0
    while True:
        magic = blob[pos:pos + 6]
        if magic not in (b"070701", b"070702"):
            raise ImageError(f"bad cpio magic at {pos}: {magic!r}")
        f = [int(blob[pos + 6 + i * 8: pos + 14 + i * 8], 16) for i in range(13)]
        _ino, mode, uid, gid, nlink, mtime, fsize, _dmaj, _dmin, rmaj, rmin, nsize, _chk = f
        name_start = pos + 110
        name = blob[name_start:name_start + nsize - 1].decode("utf-8", "surrogateescape")
        data_start = _align4(name_start + nsize)
        data = blob[data_start:data_start + fsize]
        pos = _align4(data_start + fsize)
        if name == "TRAILER!!!":
            break
        entries.append(CpioEntry(name, mode, data, uid, gid, mtime, rmaj, rmin, nlink))
    return entries


def cpio_write(entries: list[CpioEntry]) -> bytes:
    out = io.BytesIO()

    def emit(ino: int, e: CpioEntry) -> None:
        name = e.name.encode("utf-8", "surrogateescape") + b"\x00"
        hdr = "070701" + "".join(f"{v:08X}" for v in (
            ino, e.mode, e.uid, e.gid, e.nlink, e.mtime, len(e.data), 0, 0,
            e.rdevmajor, e.rdevminor, len(name), 0))
        out.write(hdr.encode("ascii") + name)
        out.write(b"\x00" * (_align4(out.tell()) - out.tell()))
        out.write(e.data)
        out.write(b"\x00" * (_align4(out.tell()) - out.tell()))

    for ino, e in enumerate(sorted(entries, key=lambda x: x.name), start=300000):
        emit(ino, e)
    emit(0, CpioEntry("TRAILER!!!", 0))
    out.write(b"\x00" * (_pages(out.tell(), 512) - out.tell()))
    return out.getvalue()


def _type_char(mode: int) -> str:
    return {stat.S_IFDIR: "d", stat.S_IFLNK: "l", stat.S_IFCHR: "c", stat.S_IFBLK: "b",
            stat.S_IFREG: "-", stat.S_IFIFO: "p", stat.S_IFSOCK: "s"}.get(stat.S_IFMT(mode), "?")


# --------------------------------------------------------------------------- ramdisk merge
def load_manifest(path: Path) -> list[dict]:
    """
    Manifest lines (comments with #):
        dir   <path> <octal-mode>
        file  <path> <octal-mode> <source-relative-to-overlay>
        link  <path> <target>
        nod   <path> <octal-mode> c|b <major> <minor>
        rename <from> <to>          (rename an entry of the stock ramdisk)
        remove <path>               (drop an entry of the stock ramdisk)
    """
    ops = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        kind = parts[0]
        need = {"dir": 3, "file": 4, "link": 3, "nod": 6, "rename": 3, "remove": 2}
        if kind not in need or len(parts) != need[kind]:
            raise ImageError(f"{path}:{lineno}: invalid manifest line: {raw!r}")
        ops.append({"kind": kind, "args": parts[1:], "line": lineno})
    return ops


def build_ramdisk(base: bytes, overlay: Path, manifest: Path) -> tuple[bytes, list[str]]:
    base_mtk, base_payload = mtk_unwrap(base)
    entries = {e.name: e for e in cpio_read(base_payload)}
    log: list[str] = []
    for op in load_manifest(manifest):
        k, a = op["kind"], op["args"]
        name = a[0].lstrip("/")
        if k == "rename":
            src, dst = name, a[1].lstrip("/")
            if src not in entries:
                raise ImageError(f"manifest line {op['line']}: {src} not in stock ramdisk")
            e = entries.pop(src)
            e.name = dst
            entries[dst] = e
            log.append(f"rename {src} -> {dst}")
        elif k == "remove":
            entries.pop(name, None)
            log.append(f"remove {name}")
        elif k == "dir":
            entries[name] = CpioEntry(name, stat.S_IFDIR | int(a[1], 8), nlink=2)
            log.append(f"dir    {name}")
        elif k == "file":
            src = overlay / a[2]
            if not src.is_file():
                raise ImageError(f"manifest line {op['line']}: missing file {src}")
            data = src.read_bytes()
            if data.startswith(b"#!"):
                data = data.replace(b"\r\n", b"\n")  # never ship CRLF shell scripts
            entries[name] = CpioEntry(name, stat.S_IFREG | int(a[1], 8), data)
            log.append(f"file   {name} ({len(data)} bytes)")
        elif k == "link":
            entries[name] = CpioEntry(name, stat.S_IFLNK | 0o777, a[1].encode())
            log.append(f"link   {name} -> {a[1]}")
        elif k == "nod":
            dev = stat.S_IFCHR if a[2] == "c" else stat.S_IFBLK
            entries[name] = CpioEntry(name, dev | int(a[1], 8), rdevmajor=int(a[3]), rdevminor=int(a[4]))
            log.append(f"nod    {name} {a[2]} {a[3]}:{a[4]}")
    # make sure every parent directory exists
    for n in list(entries):
        parent = os.path.dirname(n)
        while parent and parent not in entries:
            entries[parent] = CpioEntry(parent, stat.S_IFDIR | 0o755, nlink=2)
            parent = os.path.dirname(parent)
    payload = gzip.compress(cpio_write(list(entries.values())), compresslevel=9, mtime=0)
    if base_mtk is not None:
        return mtk_wrap(payload, base_mtk["name"], base_mtk["maddr"], base_mtk["mode"]), log
    return payload, log


# --------------------------------------------------------------------------- commands
def cmd_info(args: argparse.Namespace) -> int:
    data = Path(args.image).read_bytes()
    img = BootImage.parse(data)
    h = img.header
    if img.zte_header:
        z = img.zte_header
        print(f"ZTE header : type={z[4:8].decode(errors='replace')!r} "
              f"version={z[0x14:0x40].split(bytes(1))[0].decode(errors='replace')!r} "
              f"payload_len=0x{struct.unpack_from('>I', z, 0x44)[0]:x}")
    else:
        print("ZTE header : none")
    print(f"page_size  : {h.page_size}")
    print(f"name       : {h.name.rstrip(bytes(1)).decode(errors='replace')!r}")
    print(f"cmdline    : {h.cmdline.rstrip(bytes(1)).decode(errors='replace')!r}")
    print(f"kernel     : {h.kernel_size} bytes @ 0x{h.kernel_addr:08x}")
    print(f"ramdisk    : {h.ramdisk_size} bytes @ 0x{h.ramdisk_addr:08x}")
    print(f"second     : {h.second_size} bytes @ 0x{h.second_addr:08x}")
    print(f"tags_addr  : 0x{h.tags_addr:08x}")
    for label, blob in (("kernel", img.kernel), ("ramdisk", img.ramdisk)):
        info, payload = mtk_unwrap(blob)
        print(f"{label:<11}: MTK header {info}" if info else f"{label:<11}: no MTK header",
              f"payload {len(payload)} bytes")
    used = len(data) - img.trailing_size
    print(f"used       : {used} of {len(data)} bytes ({used * 100 // max(len(data), 1)}%)")
    return 0


def cmd_unpack(args: argparse.Namespace) -> int:
    data = Path(args.image).read_bytes()
    img = BootImage.parse(data)
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    k_info, kernel = mtk_unwrap(img.kernel)
    r_info, ramdisk = mtk_unwrap(img.ramdisk)
    (out / "kernel.zImage").write_bytes(kernel)
    (out / "ramdisk.cpio.gz").write_bytes(ramdisk)
    (out / "ramdisk.mtk").write_bytes(img.ramdisk)
    if img.second:
        (out / "second.bin").write_bytes(img.second)
    if img.zte_header:
        (out / "zte_header.bin").write_bytes(img.zte_header)
    h = img.header
    meta = {
        "kernel_addr": h.kernel_addr, "ramdisk_addr": h.ramdisk_addr, "second_addr": h.second_addr,
        "tags_addr": h.tags_addr, "page_size": h.page_size, "dt_size": h.dt_size, "unused": h.unused,
        "name": h.name.rstrip(b"\x00").decode("latin-1"),
        "cmdline": h.cmdline.rstrip(b"\x00").decode("latin-1"),
        "extra_cmdline": h.extra_cmdline.rstrip(b"\x00").decode("latin-1"),
        "kernel_mtk": k_info, "ramdisk_mtk": r_info, "zte_header": img.zte_header is not None,
        "source_size": len(data),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"unpacked into {out}")
    return 0


def _load_unpacked(d: Path) -> BootImage:
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))

    def wrap(payload: bytes, info: dict | None) -> bytes:
        return mtk_wrap(payload, info["name"], info["maddr"], info["mode"]) if info else payload

    hdr = BootHeader(
        0, meta["kernel_addr"], 0, meta["ramdisk_addr"], 0, meta["second_addr"], meta["tags_addr"],
        meta["page_size"], meta["dt_size"], meta["unused"],
        meta["name"].encode("latin-1").ljust(16, b"\x00"),
        meta["cmdline"].encode("latin-1").ljust(512, b"\x00"), b"\x00" * 32,
        meta["extra_cmdline"].encode("latin-1").ljust(1024, b"\x00"),
    )
    zte = (d / "zte_header.bin").read_bytes() if meta["zte_header"] else None
    second = (d / "second.bin").read_bytes() if (d / "second.bin").exists() else b""
    return BootImage(zte, hdr, wrap((d / "kernel.zImage").read_bytes(), meta["kernel_mtk"]),
                     wrap((d / "ramdisk.cpio.gz").read_bytes(), meta["ramdisk_mtk"]), second, meta=meta)


def cmd_repack(args: argparse.Namespace) -> int:
    img = _load_unpacked(Path(args.unpacked))
    if args.ramdisk:
        rd = Path(args.ramdisk).read_bytes()
        info, _ = mtk_unwrap(rd)
        img.ramdisk = rd if info else mtk_wrap(rd, img.meta["ramdisk_mtk"]["name"]) if img.meta["ramdisk_mtk"] else rd
    if args.kernel:
        kz = Path(args.kernel).read_bytes()
        info, _ = mtk_unwrap(kz)
        img.kernel = kz if info else mtk_wrap(kz, img.meta["kernel_mtk"]["name"]) if img.meta["kernel_mtk"] else kz
    blob = img.build()
    if len(blob) > args.max_size:
        raise ImageError(f"image is {len(blob)} bytes, larger than the {args.max_size}-byte partition")
    if args.pad:
        blob += b"\x00" * (args.max_size - len(blob))
    Path(args.out).write_bytes(blob)
    BootImage.parse(blob)  # self-check: the result must parse again
    print(f"wrote {args.out}: {len(blob)} bytes, sha256 {hashlib.sha256(blob).hexdigest()}")
    return 0


def cmd_cpio_list(args: argparse.Namespace) -> int:
    _, payload = mtk_unwrap(Path(args.cpio).read_bytes())
    for e in cpio_read(payload):
        target = f" -> {e.data.decode(errors='replace')}" if stat.S_ISLNK(e.mode) else ""
        dev = f" {e.rdevmajor},{e.rdevminor}" if stat.S_ISCHR(e.mode) or stat.S_ISBLK(e.mode) else ""
        print(f"{_type_char(e.mode)}{stat.S_IMODE(e.mode):04o} {e.uid}:{e.gid} {len(e.data):>9}{dev} {e.name}{target}")
    return 0


def cmd_mkramdisk(args: argparse.Namespace) -> int:
    blob, log = build_ramdisk(Path(args.base).read_bytes(), Path(args.overlay), Path(args.manifest))
    Path(args.out).write_bytes(blob)
    if args.verbose:
        print("\n".join(log))
    print(f"wrote {args.out}: {len(blob)} bytes")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("info"); s.add_argument("image"); s.set_defaults(fn=cmd_info)
    s = sub.add_parser("unpack"); s.add_argument("image"); s.add_argument("outdir"); s.set_defaults(fn=cmd_unpack)
    s = sub.add_parser("repack")
    s.add_argument("unpacked"); s.add_argument("out")
    s.add_argument("--ramdisk", help="replacement ramdisk (cpio.gz, with or without MTK header)")
    s.add_argument("--kernel", help="replacement zImage (with or without MTK header)")
    s.add_argument("--max-size", type=lambda v: int(v, 0), default=BOOTIMG_PARTITION_SIZE)
    s.add_argument("--pad", action="store_true", help="pad output to --max-size (full partition image)")
    s.set_defaults(fn=cmd_repack)
    s = sub.add_parser("cpio-list"); s.add_argument("cpio"); s.set_defaults(fn=cmd_cpio_list)
    s = sub.add_parser("mkramdisk")
    s.add_argument("--base", required=True); s.add_argument("--overlay", required=True)
    s.add_argument("--manifest", required=True); s.add_argument("--out", required=True)
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_mkramdisk)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (ImageError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
