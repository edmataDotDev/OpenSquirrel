from __future__ import annotations

import errno
import logging
import os
import queue
import select
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional


LOG = logging.getLogger(__name__)

CONFIGFS = Path("/sys/kernel/config")
GADGET = CONFIGFS / "usb_gadget" / "opensquirrel"
FUNCTIONFS_MOUNT = Path("/dev/ffs-opensquirrel")
FUNCTION_NAME = "accessory"
FUNCTIONFS_DESCRIPTORS_MAGIC = 1
FUNCTIONFS_STRINGS_MAGIC = 2
LANGUAGE_EN_US = 0x0409
EVENT_SIZE = 12
AOA_VENDOR_ID = 0x18D1
AOA_PRODUCT_ID = 0x2D00
EVENT_NAMES = {
    0: "BIND",
    1: "UNBIND",
    2: "ENABLE",
    3: "DISABLE",
    4: "SETUP",
    5: "SUSPEND",
    6: "RESUME",
}
READ_SIZE = 64 * 1024
READ_QUEUE_CHUNKS = 128


def _write(path: Path, value: str) -> None:
    path.write_text(value + "\n", encoding="ascii")


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class AoaUsbDevice:
    """Direct final-mode Android Open Accessory FunctionFS gadget."""

    def __init__(self) -> None:
        self._ep0_fd: Optional[int] = None
        self._out_fd: Optional[int] = None
        self._in_fd: Optional[int] = None
        self._event_thread: Optional[threading.Thread] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._event_stop = threading.Event()
        self._reader_stop = threading.Event()
        self._read_queue: queue.Queue[bytes] = queue.Queue(maxsize=READ_QUEUE_CHUNKS)
        self.host_enabled = threading.Event()
        self.connection_epoch = 0
        self.reader_queue_drops = 0
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        if os.name != "posix":
            raise RuntimeError("The USB gadget can only run on Linux")
        self.cleanup(ignore_errors=True)
        try:
            self._prepare_kernel()
            self._create_configfs_gadget()
            self._mount_functionfs()
            self._open_control_and_publish_descriptors()
            self._link_function()
            self._open_bulk_endpoints()
            self._start_event_reader()
            self._start_data_reader()
            self._bind_udc()
            self._started = True
        except Exception:
            self.cleanup(ignore_errors=True)
            raise

    def read(self, max_bytes: int, timeout: float = 0.25) -> bytes:
        try:
            data = self._read_queue.get(timeout=timeout)
        except queue.Empty:
            return b""
        if len(data) <= max_bytes:
            return data
        raise RuntimeError("USB reader produced a chunk larger than the requested read size")

    def write(self, payload: bytes) -> bool:
        fd = self._in_fd
        if fd is None or not self.host_enabled.is_set():
            return False
        view = memoryview(payload)
        while view:
            try:
                written = os.write(fd, view)
            except BlockingIOError:
                return False
            except OSError as exc:
                if exc.errno in (errno.ENODEV, errno.ESHUTDOWN, errno.EPIPE):
                    self.host_enabled.clear()
                    return False
                raise
            if written <= 0:
                return False
            view = view[written:]
        return True

    def close(self) -> None:
        self.cleanup(ignore_errors=True)

    def cleanup(self, *, ignore_errors: bool) -> None:
        errors: list[Exception] = []
        self.host_enabled.clear()
        self._event_stop.set()
        self._reader_stop.set()

        if GADGET.exists():
            try:
                udc = GADGET / "UDC"
                if udc.exists():
                    udc.write_text("", encoding="ascii")
                    time.sleep(0.15)
            except Exception as exc:
                errors.append(exc)

        for name in ("_in_fd", "_out_fd", "_ep0_fd"):
            fd = getattr(self, name)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, name, None)

        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)
        self._reader_thread = None

        if self._event_thread is not None:
            self._event_thread.join(timeout=1.0)
        self._event_thread = None

        if FUNCTIONFS_MOUNT.exists() and os.path.ismount(FUNCTIONFS_MOUNT):
            try:
                _run(["umount", "-l", str(FUNCTIONFS_MOUNT)], check=False)
            except Exception as exc:
                errors.append(exc)

        if GADGET.exists():
            paths = (
                GADGET / "configs" / "c.1" / "ffs.accessory",
                GADGET / "configs" / "c.1" / "strings" / "0x409",
                GADGET / "configs" / "c.1" / "strings",
                GADGET / "configs" / "c.1",
                GADGET / "configs",
                GADGET / "functions" / "ffs.accessory",
                GADGET / "functions",
                GADGET / "strings" / "0x409",
                GADGET / "strings",
                GADGET,
            )
            for path in paths:
                try:
                    if path.is_symlink():
                        path.unlink()
                    elif path.exists():
                        path.rmdir()
                except OSError as exc:
                    errors.append(exc)

        self._event_stop.clear()
        self._reader_stop.clear()
        self._clear_read_queue()
        self._started = False
        if errors and not ignore_errors:
            raise RuntimeError(f"USB cleanup failed: {errors[0]}")

    def _prepare_kernel(self) -> None:
        _run(["modprobe", "dwc2"])
        _run(["modprobe", "libcomposite"])
        _run(["modprobe", "usb_f_fs"])
        if not CONFIGFS.exists():
            CONFIGFS.mkdir(parents=True, exist_ok=True)
        if not os.path.ismount(CONFIGFS):
            _run(["mount", "-t", "configfs", "none", str(CONFIGFS)])
        if not (CONFIGFS / "usb_gadget").exists():
            raise RuntimeError("USB gadget configfs is unavailable")

    def _create_configfs_gadget(self) -> None:
        GADGET.mkdir(parents=True)
        _write(GADGET / "idVendor", f"0x{AOA_VENDOR_ID:04x}")
        _write(GADGET / "idProduct", f"0x{AOA_PRODUCT_ID:04x}")
        _write(GADGET / "bcdUSB", "0x0200")
        _write(GADGET / "bcdDevice", "0x0100")
        _write(GADGET / "bMaxPacketSize0", "0x40")
        _write(GADGET / "max_speed", "high-speed")

        strings = GADGET / "strings" / "0x409"
        strings.mkdir(parents=True)
        _write(strings / "serialnumber", "OPENSQUIRREL001")
        _write(strings / "manufacturer", "Google")
        _write(strings / "product", "Android Accessory")

        config = GADGET / "configs" / "c.1"
        config.mkdir(parents=True)
        _write(config / "MaxPower", "250")
        _write(config / "bmAttributes", "0x80")
        config_strings = config / "strings" / "0x409"
        config_strings.mkdir(parents=True)
        _write(config_strings / "configuration", "Android Accessory")

        (GADGET / "functions" / "ffs.accessory").mkdir(parents=True)

    def _mount_functionfs(self) -> None:
        FUNCTIONFS_MOUNT.mkdir(parents=True, exist_ok=True)
        _run(["mount", "-t", "functionfs", FUNCTION_NAME, str(FUNCTIONFS_MOUNT)])

    def _open_control_and_publish_descriptors(self) -> None:
        ep0 = self._wait_for_path(FUNCTIONFS_MOUNT / "ep0")
        self._ep0_fd = os.open(ep0, os.O_RDWR)
        os.write(self._ep0_fd, self._descriptors())
        os.write(self._ep0_fd, self._strings())

    def _link_function(self) -> None:
        link = GADGET / "configs" / "c.1" / "ffs.accessory"
        link.symlink_to(GADGET / "functions" / "ffs.accessory")

    def _open_bulk_endpoints(self) -> None:
        ep1 = self._wait_for_path(FUNCTIONFS_MOUNT / "ep1")
        ep2 = self._wait_for_path(FUNCTIONFS_MOUNT / "ep2")
        self._out_fd = os.open(ep1, os.O_RDONLY)
        self._in_fd = os.open(ep2, os.O_WRONLY | os.O_NONBLOCK)

    def _start_event_reader(self) -> None:
        if self._ep0_fd is None:
            raise RuntimeError("FunctionFS control endpoint is not open")
        os.set_blocking(self._ep0_fd, False)
        self._event_stop.clear()
        self._event_thread = threading.Thread(target=self._event_loop, name="usb-events", daemon=True)
        self._event_thread.start()

    def _start_data_reader(self) -> None:
        self._reader_stop.clear()
        self._clear_read_queue()
        self.reader_queue_drops = 0
        self._reader_thread = threading.Thread(target=self._reader_loop, name="usb-reader", daemon=True)
        self._reader_thread.start()

    def _reader_loop(self) -> None:
        while not self._reader_stop.is_set():
            if not self.host_enabled.wait(0.25):
                continue
            fd = self._out_fd
            if fd is None:
                return
            try:
                data = os.read(fd, READ_SIZE)
            except OSError as exc:
                if exc.errno in (errno.ENODEV, errno.ESHUTDOWN, errno.EPIPE):
                    self.host_enabled.clear()
                    continue
                if self._reader_stop.is_set() or exc.errno == errno.EBADF:
                    return
                LOG.exception("USB bulk reader failed")
                self.host_enabled.clear()
                continue
            if not data:
                self.host_enabled.clear()
                continue
            try:
                self._read_queue.put_nowait(data)
            except queue.Full:
                self.reader_queue_drops += 1

    def _clear_read_queue(self) -> None:
        while True:
            try:
                self._read_queue.get_nowait()
            except queue.Empty:
                return

    def _bind_udc(self) -> None:
        devices = sorted(path.name for path in Path("/sys/class/udc").iterdir())
        if not devices:
            raise RuntimeError("No UDC is available; check the dwc2 peripheral-mode boot setting")
        _write(GADGET / "UDC", devices[0])
        LOG.info("Bound AOA gadget 18d1:2d00 to UDC %s", devices[0])

    def _event_loop(self) -> None:
        fd = self._ep0_fd
        if fd is None:
            return
        while not self._event_stop.is_set():
            try:
                readable, _, _ = select.select([fd], [], [], 0.25)
                if not readable:
                    continue
                data = os.read(fd, EVENT_SIZE * 8)
            except (OSError, ValueError):
                return
            for offset in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                event_type = data[offset + 8]
                name = EVENT_NAMES.get(event_type, f"UNKNOWN-{event_type}")
                if event_type == 2:
                    self._clear_read_queue()
                    self.connection_epoch += 1
                    self.host_enabled.set()
                elif event_type in (1, 3):
                    self.host_enabled.clear()
                    self._clear_read_queue()
                    self.connection_epoch += 1
                if event_type == 4:
                    LOG.warning("Unexpected FunctionFS SETUP request; direct AOA mode expects bulk I/O only")
                else:
                    LOG.info("FunctionFS event: %s", name)

    @staticmethod
    def _wait_for_path(path: Path, timeout: float = 3.0) -> str:
        deadline = time.monotonic() + timeout
        while not path.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Timed out waiting for {path}")
            time.sleep(0.05)
        return str(path)

    @staticmethod
    def _descriptors() -> bytes:
        interface = bytes((9, 4, 0, 0, 2, 0xFF, 0xFF, 0x00, 1))
        fs_out = bytes((7, 5, 0x01, 0x02, 64, 0, 0))
        fs_in = bytes((7, 5, 0x81, 0x02, 64, 0, 0))
        hs_out = bytes((7, 5, 0x01, 0x02, 0, 2, 0))
        hs_in = bytes((7, 5, 0x81, 0x02, 0, 2, 0))
        payload = interface + fs_out + fs_in + interface + hs_out + hs_in
        header = (
            FUNCTIONFS_DESCRIPTORS_MAGIC.to_bytes(4, "little")
            + (16 + len(payload)).to_bytes(4, "little")
            + (3).to_bytes(4, "little")
            + (3).to_bytes(4, "little")
        )
        return header + payload

    @staticmethod
    def _strings() -> bytes:
        label = b"Android Accessory\x00"
        language = LANGUAGE_EN_US.to_bytes(2, "little") + label
        header = (
            FUNCTIONFS_STRINGS_MAGIC.to_bytes(4, "little")
            + (16 + len(language)).to_bytes(4, "little")
            + (1).to_bytes(4, "little")
            + (1).to_bytes(4, "little")
        )
        return header + language
