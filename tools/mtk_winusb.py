"""Run mtkclient's mtk.py with the fixes the B760H (MT8127) needs.

1. libusb's native WinUSB backend instead of UsbDk (Windows only): mtkclient always asks
   libusb for UsbDk, but the B760H preloader (0E8D:2000) is visible for only ~2.5 s and
   opening it through UsbDk hangs, while WinUSB (bound with Zadig) handshakes in ~0.1 s.
2. The MT8127 legacy DA does not know USB_CHECK_STATUS (0x72): mtkclient v2.1.4.1 crashes
   ("'NoneType' object is not subscriptable") and the stray command desyncs the next one.
   Never send it on MT8127; stay at the current USB speed.
3. Skip the ME_ID query on MT8127, pace small command writes, drain the stale DA byte
   before eMMC writes too, and exit non-zero when a write fails (see _patch_legacy_da).

usage: python mtk_winusb.py <path/to/mtk.py> [mtk arguments...]
"""
import os
import runpy
import sys

import usb.backend.libusb1 as libusb1

_get_backend = libusb1.get_backend


def _get_backend_without_usbdk(*args, **kwargs):
    backend = _get_backend(*args, **kwargs)
    if backend is not None:
        # libusb_set_option(ctx, LIBUSB_OPTION_USE_USBDK) is the only option mtkclient sets
        backend.lib.libusb_set_option = lambda *_args: 0
    return backend


def _patch_legacy_da() -> None:
    from mtkclient.Library.DA.legacy import dalegacy_lib

    cls = next(c for c in vars(dalegacy_lib).values()
               if isinstance(c, type) and hasattr(c, "check_usb_cmd"))
    original = cls.check_usb_cmd

    def check_usb_cmd(self):
        # After stage 2 the MT8127 DA leaves one unread byte (0x04) behind read_flash_info, so
        # every later reply is shifted by one (e.g. SDMMC_SWITCH_PART answers 0x04). Drain it
        # instead of sending 0x72, and report "high speed" so no reconnect is attempted.
        if self.config.hwcode == 0x8127:
            ep_in = self.mtk.port.cdc.EP_IN
            try:
                stale = bytes(ep_in.read(ep_in.wMaxPacketSize, timeout=300))
                self.info(f"drained stale DA bytes: {stale.hex()}")
            except Exception:  # timeout: nothing pending
                pass
            return b"\x01"
        speed = original(self)
        return speed if speed is not None else b"\x01"

    cls.check_usb_cmd = check_usb_cmd

    # readflash() drains via check_usb_cmd() before its command, sdmmc_write_data() does not: the
    # stale byte (0xc1 here) is then read as the header ACK and the write is refused. Drain first,
    # and exit non-zero on failure (mtk.py itself exits 0, so callers would carry on as if written).
    original_write_data = cls.sdmmc_write_data

    def sdmmc_write_data(self, *args, **kwargs):
        if self.config.hwcode == 0x8127:
            self.check_usb_cmd()
        if not original_write_data(self, *args, **kwargs):
            sys.exit("sdmmc_write_data failed: nothing (or not all) was written")
        return True

    cls.sdmmc_write_data = sdmmc_write_data

    # The MT8127 preloader has no ME_ID: get_meid() only sends GET_BL_VER (0xFE) and returns
    # None, and at full speed (no debug logging) that read stalls the WinUSB pipe, which then
    # breaks the DA upload with USBError(5). Skip it on this chip.
    from mtkclient.Library.mtk_preloader import Preloader
    original_get_meid = Preloader.get_meid

    def get_meid(self):
        if self.config.hwcode == 0x8127:
            return None
        return original_get_meid(self)

    Preloader.get_meid = get_meid

    # With --debugmode (slow per-transfer logging) the preloader handshake and DA upload
    # work; at full speed the preloader stalls (USBError 32/5). Pace small command writes.
    import time
    from mtkclient.Library.Connection.usblib import UsbClass
    original_write = UsbClass.write

    def write(self, command, pktsize=None):
        res = original_write(self, command, pktsize)
        if len(command) <= 16:
            time.sleep(0.003)
        return res

    UsbClass.write = write


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    script = os.path.abspath(sys.argv[1])
    if os.name == "nt":
        libusb1.get_backend = _get_backend_without_usbdk
    sys.argv = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(script))
    _patch_legacy_da()
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
