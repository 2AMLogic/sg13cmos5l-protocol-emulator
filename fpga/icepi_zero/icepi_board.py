"""Board-local Icepi operations. This stdlib module can also run over SSH stdio."""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def detect_openfpgaloader_board(loader_bin: str) -> str | None:
    proc = subprocess.run(
        [loader_bin, "--list-boards"], capture_output=True, text=True, check=False, timeout=10
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = f" ({err[0]})" if err else ""
        print(
            f"warning: '{loader_bin} --list-boards' exited with status {proc.returncode}{detail}; "
            "falling back to raw FT231X JTAG pin map (-c ft231X --pins=7:3:5:6)",
            file=sys.stderr,
        )
        return None
    tokens = set(re.findall(r"[A-Za-z0-9_-]+", proc.stdout or ""))
    if "icepi-zero" in tokens:
        return "icepi-zero"
    if "icepi_zero" in tokens:
        return "icepi_zero"
    return None


def nonempty_ftdi_serial(value: str) -> str:
    if value == "":
        raise argparse.ArgumentTypeError("FTDI serial number must not be empty")
    return value


def build_openfpgaloader_cmd(
    loader_bin: str,
    bitstream: Path,
    write_flash: bool = False,
    ftdi_serial: str | None = None,
) -> list[str]:
    board = detect_openfpgaloader_board(loader_bin)
    if board is not None:
        cmd = [loader_bin, "-b", board]
    else:
        # Older distro packages (e.g. Debian openfpgaloader 0.13.1) predate the
        # `icepi-zero` board table entry; use the manufacturer's FT231X JTAG pin map.
        cmd = [loader_bin, "-c", "ft231X", "--pins=7:3:5:6"]
    if ftdi_serial is not None:
        cmd.extend(["--ftdi-serial", nonempty_ftdi_serial(ftdi_serial)])
    cmd.append(str(bitstream))
    if write_flash:
        cmd.append("--write-flash")
    return cmd


class _PosixTermiosSerial:
    """Zero-dependency POSIX `termios` + `select` 8N1 raw serial port fallback
    used when `pyserial` is not installed (e.g. PEP 668 externally-managed Linux hosts)."""

    def __init__(self, port: str, baudrate: int, timeout: float) -> None:
        import os
        import termios

        self._os = os
        self._termios = termios
        self.port = port
        self.baudrate = baudrate
        self.timeout = float(timeout)
        flags = os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK
        self._fd = os.open(port, flags)
        try:
            self._configure()
        except Exception:
            os.close(self._fd)
            self._fd = -1
            raise

    def _configure(self) -> None:
        t = self._termios
        attrs = t.tcgetattr(self._fd)
        # Linux speeds are encoded tokens (e.g. B115200 == 4098).
        speed = getattr(t, f"B{self.baudrate}", None)
        custom_speed = speed is None
        if self.baudrate <= 0 or (custom_speed and sys.platform != "darwin"):
            raise ValueError(f"unsupported baud rate {self.baudrate} on {self.port}")
        if custom_speed:
            speed = t.B115200  # configure raw mode before applying IOSSIOSPEED
        attrs[0] = 0  # iflag: raw, no IXON/IXOFF/ICRNL/BRKINT/PARMRK
        attrs[1] = 0  # oflag: raw, no OPOST
        cflag = t.CS8 | t.CREAD | t.CLOCAL
        if hasattr(t, "CRTSCTS"):
            cflag &= ~t.CRTSCTS
        attrs[2] = cflag
        attrs[3] = 0  # lflag: non-canonical, no ECHO/ICANON/ISIG/IEXTEN
        attrs[6][t.VMIN] = 0
        attrs[6][t.VTIME] = 0
        attrs[4] = speed
        attrs[5] = speed
        try:
            t.tcsetattr(self._fd, t.TCSANOW, attrs)
        except t.error as exc:
            raise RuntimeError(
                f"failed to set {self.baudrate} baud on {self.port} via termios: {exc}"
            ) from exc

        if custom_speed:
            import fcntl
            import struct

            iossiospeed = 0x80085402 if struct.calcsize("P") == 8 else 0x80045402
            try:
                fcntl.ioctl(self._fd, iossiospeed, struct.pack("N", self.baudrate))
            except OSError as exc:
                raise RuntimeError(
                    f"failed to set {self.baudrate} baud on {self.port} via macOS IOSSIOSPEED: {exc}"
                ) from exc
            return

        readback = t.tcgetattr(self._fd)
        if readback[4] != speed or readback[5] != speed:
            raise RuntimeError(
                f"termios baud mismatch on {self.port}: requested {self.baudrate} "
                f"(speed token {speed}), achieved ispeed={readback[4]} ospeed={readback[5]}"
            )

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._fd >= 0:
            self._os.close(self._fd)
            self._fd = -1

    def reset_input_buffer(self) -> None:
        self._termios.tcflush(self._fd, self._termios.TCIFLUSH)

    def reset_output_buffer(self) -> None:
        self._termios.tcflush(self._fd, self._termios.TCOFLUSH)

    def write(self, data: bytes) -> int:
        import select
        import time

        mv = memoryview(data)
        sent = 0
        deadline = time.monotonic() + max(self.timeout, 1.0)
        while sent < len(mv):
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"serial write timeout on {self.port} after {sent}/{len(mv)} bytes")
            _, wlist, _ = select.select([], [self._fd], [], rem)
            if not wlist:
                raise TimeoutError(f"serial write timeout on {self.port} after {sent}/{len(mv)} bytes")
            n = self._os.write(self._fd, mv[sent:])
            sent += n
        return sent

    def read(self, n: int) -> bytes:
        import errno
        import select
        import time

        out = bytearray()
        deadline = time.monotonic() + self.timeout
        while len(out) < n:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            rlist, _, _ = select.select([self._fd], [], [], rem)
            if not rlist:
                break
            try:
                chunk = self._os.read(self._fd, n - len(out))
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    continue
                raise
            if not chunk:
                break
            out.extend(chunk)
        return bytes(out)


# icepi_zero.lpf: uo_out_pad[7:0], uio_io[7:0], then the four probe outputs.
FPGA_HEADER_GPIOS = range(8, 28)


def guard_stacked_pi() -> None:
    pinctrl = shutil.which("pinctrl")
    tool = pinctrl or shutil.which("raspi-gpio")
    if tool is None:
        raise RuntimeError("stacked Pi guard requires pinctrl or raspi-gpio")

    subprocess.run([tool, "set", "14", "ip", "pn"], check=True, timeout=5)
    output = subprocess.run(
        [tool, "get", "8-27"], capture_output=True, text=True, check=True, timeout=5,
    ).stdout
    # Only accept a known GPIO input mode for the specifically numbered pin.
    # A pin's logic level alone cannot distinguish input from output.
    if pinctrl:
        input_mode = r"\s*(\d+):\s+ip\s+(?P<pull>pu|pd|pn|--)\s*\|\s*(?:hi|lo)\s*//.*"
    else:
        input_mode = r"GPIO (\d+): level=[01] (?:fsel=0 )?func=INPUT(?: pull=(?P<pull>UP|DOWN|NONE))?"
    confirmed = set()
    for line in output.splitlines():
        match = re.fullmatch(input_mode, line.strip())
        if match is None:
            raise RuntimeError(f"stacked Pi guard: cannot confirm GPIO input: {line!r}")
        pin = int(match[1])
        if pin == 14 and match["pull"] in {"pu", "pd", "UP", "DOWN"}:
            raise RuntimeError(f"stacked Pi guard: GPIO14 pull still enabled: {line!r}")
        if pin in confirmed:
            raise RuntimeError(f"stacked Pi guard: duplicate GPIO{pin} readback")
        confirmed.add(pin)
    if confirmed != set(FPGA_HEADER_GPIOS):
        missing = sorted(set(FPGA_HEADER_GPIOS) - confirmed)
        raise RuntimeError(f"stacked Pi guard: incomplete GPIO8..27 readback (missing {missing})")


def program_bitstream(bitstream: Path, write_flash: bool, ftdi_serial: str | None, guard: bool) -> None:
    loader = shutil.which("openFPGALoader")
    if loader is None:
        for candidate in ("/opt/homebrew/bin/openFPGALoader", "/usr/bin/openFPGALoader"):
            if Path(candidate).exists():
                loader = candidate
                break
    if loader is None:
        raise FileNotFoundError("openFPGALoader not found on PATH")
    cmd = build_openfpgaloader_cmd(loader, bitstream, write_flash=write_flash, ftdi_serial=ftdi_serial)
    if guard:
        guard_stacked_pi()
    print(f"==> Running: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True, timeout=120)


def serve_serial(device: str, baud: int, timeout: float) -> None:
    """Each request is an opcode and a big-endian uint32 size, plus bytes for W.

    A read replies with exactly size bytes. All other operations reply with a
    single '+' on completion. A short frame or serial error closes the session.
    """
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    with _PosixTermiosSerial(device, baud, timeout) as serial:
        while header := source.read(5):
            op, size = struct.unpack(">cI", header)
            if op == b"R":
                data = serial.read(size)
                if len(data) != size:
                    raise TimeoutError(f"short serial read on {device}: got {len(data)}/{size} bytes")
                sink.write(data)
            else:
                if op == b"W":
                    data = source.read(size)
                    if len(data) != size:
                        raise EOFError("truncated serial write request")
                    serial.write(data)
                elif op == b"I" and size == 0:
                    serial.reset_input_buffer()
                elif op == b"O" and size == 0:
                    serial.reset_output_buffer()
                else:
                    raise ValueError(f"invalid serial request {header!r}")
                sink.write(b"+")
            sink.flush()


def main(argv: list[str]) -> None:
    if argv[0] == "serial":
        _, device, baud, timeout = argv
        serve_serial(device, int(baud), float(timeout))
    elif argv[0] == "flash":
        _, digest, destination, *selector = argv
        with tempfile.TemporaryDirectory(prefix="icepi_") as tmp:
            bitstream = Path(tmp) / "icepi_zero.bit"
            data = sys.stdin.buffer.read()
            if not data or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("incomplete or corrupt bitstream received over SSH")
            bitstream.write_bytes(data)
            program_bitstream(bitstream, destination == "flash", selector[0] if selector else None, guard=True)
            print(f"PROGRAMMED {digest}", flush=True)
    else:
        raise ValueError("unknown board operation")


if __name__ == "__main__":
    main(sys.argv[1:])
