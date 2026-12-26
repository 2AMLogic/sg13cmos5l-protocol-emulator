"""Workstation side of the stdlib-only Icepi SSH transport."""

from __future__ import annotations

import re
import shlex
import socket
import struct
import subprocess
import time
from pathlib import Path

import icepi_board


def split_endpoint(endpoint: str) -> tuple[str | None, str]:
    # Linux serial by-path names contain colons. Only the first component
    # can be an scp-style host prefix, as in pi@rig:/dev/ttyUSB0.
    prefix = endpoint.partition("/")[0]
    if "//" not in endpoint and ":" not in prefix and "@" not in prefix:
        return None, endpoint
    # Host aliases (including SSH config for ports and keys) and Linux devices.
    match = re.fullmatch(r"ssh://((?:[\w.][\w.-]*@)?[\w][\w.-]*)(/dev/[^\s,]+)", endpoint)
    if not match or ".." in Path(match[2]).parts:
        raise ValueError(f"invalid board endpoint {endpoint!r}, expected ssh://[user@]host/dev/ttyUSB0")
    return match[1], match[2]


SSH_OPTIONS = ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]


def ssh_target(host: str) -> tuple[str, int]:
    """Resolve SSH config aliases without connecting. Users share the Pi's hardware."""
    try:
        config = subprocess.check_output(
            ["ssh", "-G", *SSH_OPTIONS, "--", host],
            text=True, timeout=10,
        )
        settings = dict(line.split(" ", 1) for line in config.splitlines() if " " in line)
        hostname = settings["hostname"].strip().lower().rstrip(".")
        if not hostname:
            raise ValueError("empty hostname")
        return hostname, int(settings["port"])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
        raise ValueError(f"cannot resolve SSH target {host}: {exc}") from exc


def ssh_command(host: str, *args: str) -> list[str]:
    # OpenSSH passes its command to a remote shell. Quote the whole argument
    # vector, including device names, and leave stdin available for binary data.
    source = Path(icepi_board.__file__).read_text(encoding="utf-8")
    command = shlex.join(["python3", "-u", "-c", source, *args])
    return ["ssh", *SSH_OPTIONS, "--", host, command]


def flash_over_ssh(host: str, bitstream: Path, digest: str, persistent: bool, serial: str | None) -> None:
    args = ["flash", digest, "flash" if persistent else "sram"]
    if serial is not None:
        args.append(serial)
    with bitstream.open("rb") as data:
        try:
            result = subprocess.run(ssh_command(host, *args), stdin=data, capture_output=True, timeout=165, check=False)
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"SSH programming timed out on {host}") from None
    if result.returncode:
        detail = (result.stderr or result.stdout).decode(errors="replace").strip()
        raise RuntimeError(f"SSH programming failed on {host} (exit {result.returncode}): {detail}")
    if not result.stdout.endswith(f"PROGRAMMED {digest}\n".encode()):
        raise RuntimeError(f"missing programming acknowledgement from {host}")


class SshSerial:
    """A bounded serial session with the same read/write/flush API as the local tty."""

    def __init__(self, host: str, device: str, baud: int, timeout: float):
        self.host = host
        self.timeout = timeout
        self.socket, child = socket.socketpair()
        try:
            with child:
                self.process = subprocess.Popen(
                    ssh_command(host, "serial", device, str(baud), str(timeout)), stdin=child, stdout=child,
                )
        except BaseException:
            self.socket.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.socket.close()  # EOF tells the remote helper to close the tty
        if exc_type is not None:
            self.process.kill()
        try:
            status = self.process.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise TimeoutError(f"SSH serial session on {self.host} did not close") from None
        if exc_type is None and status:
            raise RuntimeError(f"SSH serial session on {self.host} exited {status}")

    def _request(self, op: bytes, size: int = 0, data: bytes = b"") -> bytes:
        # The first operation may also include SSH authentication and Pi startup.
        timeout = self.timeout + (10 if op == b"I" else 1)
        deadline = time.monotonic() + timeout
        self.socket.settimeout(timeout)
        self.socket.sendall(struct.pack(">cI", op, size) + data)
        expected = size if op == b"R" else 1
        reply = bytearray()
        while len(reply) < expected:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"SSH serial timeout on {self.host}")
            self.socket.settimeout(remaining)
            chunk = self.socket.recv(expected - len(reply))
            if not chunk:
                raise EOFError(f"short SSH serial reply from {self.host}: {len(reply)}/{expected} bytes")
            reply.extend(chunk)
        if op != b"R" and reply != b"+":
            raise ValueError(f"invalid SSH serial acknowledgement from {self.host}")
        return bytes(reply)

    def reset_input_buffer(self) -> None:
        self._request(b"I")

    def reset_output_buffer(self) -> None:
        self._request(b"O")

    def write(self, data: bytes) -> int:
        self._request(b"W", len(data), data)
        return len(data)

    def read(self, size: int) -> bytes:
        return self._request(b"R", size)
