#!/usr/bin/env python3
"""Host tool for host-supplied I2C and SWD transactions (issue #1045).

A request goes in, an image comes out; the chip's strobed reply goes in, a
decoded result or an error comes out. The tool assembles the sources in
`firmware/templates/` on demand and replaces the default request table at
the end. Each image is reproducible from committed source and identified by
the SHA-256 of its words (the evidence record names the digest for each run).

    I2C:  write N bytes (0..16) to a 7-bit address (0x08..0x77), then read
          M bytes (0..16); M = 0 is a write-only transfer, N = 0 an address
          probe (the write phase is the address alone).
    SWD:  connect, then read one word, or write one word, at a word-aligned
          32-bit address. ``status`` clears old errors and reads CTRL/STAT
          without writing the power requests. Run it before ``connect``, and
          repeat it while an acknowledgment is still high after its request
          cleared (ARM IHI 0031G, B2.3.2). ``connect`` clears old errors,
          requests debug and system power, then confirms CTRL/STAT is ready
          for single-word transfers. Both power requests and their
          acknowledgments must be set. Both commands select the sticky-error
          clear mask from DPIDR.MIN.
          Power stays on through the line reset that starts every later
          request (B4.3.3). Repeat ``status`` then ``connect`` after a FAULT
          or a target reset.

Refusal (exit 2): an unsupported or oversized request is refused BEFORE any
image or frame is produced -- an address outside UM10204's static range, a
byte count over the documented maximum (including by one), an unaligned or
out-of-range SWD address, a write without a value.

Decoding (``decode_result``): the chip reports tagged pairs on ``uo_out``,
each byte strobed on ``uio[7]``: ``0x01 b`` a data byte (for an SWD read, one
reported response slot, 0x00 / 0x01; the tool assembles the word and checks
the parity), ``0x02 s`` the status, always last. A nonzero status, a reply that stops before the status
pair (truncated), a reply with an unknown tag or the wrong number of data
bytes (malformed) are each an error, never data. Zero dependencies beyond
the Python 3 standard library.

Usage:
    python3 firmware/tools/host_txn.py i2c --address 0x50 --write 0x5A --read 1 [--out IMG]
    python3 firmware/tools/host_txn.py swd status [--out IMG]
    python3 firmware/tools/host_txn.py swd connect [--out IMG]
    python3 firmware/tools/host_txn.py swd read --address 0x20000004 [--out IMG]
    python3 firmware/tools/host_txn.py swd write --address 0x20000004 --value 0x12345678 [--out IMG]
    python3 firmware/tools/host_txn.py decode i2c --read 1 [--bytes "01 b4 02 00"] [--input FILE]
    python3 firmware/tools/host_txn.py decode swd --op read|write|status|connect [--bytes ...] [--input FILE]
    python3 firmware/tools/host_txn.py --check        # check both source templates

``--out`` writes the image (one hex word per line, ``$readmemh`` order);
``--bytes`` / ``--input`` name the strobed reply bytes. Exit codes: 0 success,
1 a result error (status, truncated, malformed), 2 a refused request or usage
error, 3 a firmware template or image output error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
sys.path.insert(0, str(TOOLS_DIR))
import asm  # noqa: E402

TEMPLATES_DIR = REPO_ROOT / "firmware" / "templates"

# ---- the result frame (both protocols) --------------------------------
TAG_DATA = 0x01
TAG_STATUS = 0x02

# ---- I2C ----------------------------------------------------------------
I2C_SRC = TEMPLATES_DIR / "i2c_txn.asm"
I2C_ADDR_MIN, I2C_ADDR_MAX = 0x08, 0x77      # UM10204 static addresses
I2C_WRITE_MAX, I2C_READ_MAX = 16, 16          # the table must fit the 256-word store
I2C_OK, I2C_ADDR_NACK, I2C_DATA_NACK, I2C_BUS_HELD = 0x00, 0x01, 0x02, 0x03
I2C_STATUS = {
    I2C_OK: "OK",
    I2C_ADDR_NACK: "no acknowledge on the address",
    I2C_DATA_NACK: "no acknowledge on a write data byte",
    I2C_BUS_HELD: "the bus was held low: no START or no STOP on the wire",
}

# ---- SWD ----------------------------------------------------------------
SWD_SRC = TEMPLATES_DIR / "swd_txn.asm"
SWD_REQ_DPIDR_R, SWD_REQ_ABORT_W, SWD_REQ_SELECT_W = 0xA5, 0x81, 0xB1
SWD_REQ_CTRL_W, SWD_REQ_CTRL_R = 0xA9, 0x8D
SWD_REQ_CSW_W, SWD_REQ_TAR_W = 0xA3, 0x8B
SWD_REQ_DRW_R, SWD_REQ_RDBUFF_R, SWD_REQ_DRW_W = 0x9F, 0xBD, 0xBB
SWD_OK, SWD_WAIT, SWD_FAULT, SWD_NO_ACK, SWD_PARITY = 0x00, 0x10, 0x11, 0x12, 0x13
SWD_STATUS = {
    SWD_OK: "OK",
    SWD_WAIT: "the target answered WAIT",
    SWD_FAULT: "the target answered FAULT",
    SWD_NO_ACK: "no valid acknowledge",
    SWD_PARITY: "read parity error",
}
#: ABORT clears STICKYORUN, WDATAERR and STICKYERR on both profiles, and STICKYCMP on a full DP.
SWD_ABORT_CLEAR_MINIMAL, SWD_ABORT_CLEAR_FULL = 0x0000001C, 0x0000001E
SWD_DPIDR_CHECK_MIN = 0xE1  # SWD table read mode that selects the ABORT path
SWD_POWER_REQUEST, SWD_POWER_ACK = 0x50000000, 0xA0000000
SWD_RESET_REQUEST, SWD_RESET_ACK = 0x04000000, 0x08000000  # CDBGRSTREQ, CDBGRSTACK
#: CTRL/STAT flags cleared by ABORT: WDATAERR, STICKYERR, STICKYCMP, STICKYORUN.
SWD_STICKY_FLAGS = 0x000000B2
#: CTRL/STAT controls that must be zero: TRNCNT[23:12], TRNMODE[3:2] and ORUNDETECT[0].
SWD_TRANSFER_CONTROLS = 0x00FFF00D
#: CSW for word accesses (Size 0b010, no address increment). The bits above depend on the target's bus: this is the
#: usual value for a Cortex-M (privileged data access by the debugger). ``--csw`` replaces it.
SWD_CSW_WORD = 0x23000002
#: a read reports 33 slots: 32 data bits LSB first, then the parity bit
SWD_READ_SLOTS = 33


class RequestError(ValueError):
    """An unsupported or oversized request: refused before anything is built."""


class ResultError(Exception):
    """The reply is truncated, malformed, or reports a failed transaction.

    Status and connect also check CTRL/STAT after the frame passes validation.
    """


class TransactionError(ResultError):
    def __init__(self, protocol: str, status: int, message: str, frame: bytes):
        super().__init__(f"{protocol}: {message} (status 0x{status:02X})")
        self.kind = "status"
        self.protocol = protocol
        self.status = status
        self.message = message
        self.frame = frame


def _frame_error(protocol: str, kind: str, detail: str, frame: bytes) -> ResultError:
    err = ResultError(f"{protocol}: {kind} result: {detail}")
    err.kind = kind
    err.frame = frame
    return err


# =======================================================================
# Images
# =======================================================================


def _ldi(rd: int, imm: int) -> int:
    """An `LDI Rd, imm8` word: the table's encoding (never executed)."""
    return 0x1000 | (rd << 10) | (imm & 0xFF)


def _even_parity(value: int) -> int:
    return bin(value).count("1") & 1


def _template_code(src: Path, default: List[int]) -> List[int]:
    """Assemble the template and verify the table before replacing it."""
    program = asm.assemble_file(src)
    words = program.words
    table = len(words) - len(default)
    if table <= 0 or words[table:] != default or program.instructions[table - 1].mnemonic != "HALT":
        raise RuntimeError(f"{src.name}: expected the default request table immediately after HALT")
    code = program.instructions[:table]
    if not any(load.word == _ldi(3, table) and store.text == "WCTL PM_ADDR, R3"
               for load, store in zip(code, code[1:])):
        raise RuntimeError(f"{src.name}: PM_ADDR setup does not point to the table at 0x{table:02X}")
    return words[:table]


@dataclass(frozen=True)
class Image:
    protocol: str
    words: List[int]
    request: str

    @property
    def sha256(self) -> str:
        return image_digest(self.words)

    def render(self) -> str:
        return "".join(f"{w:04X}\n" for w in self.words)


def image_digest(words: Sequence[int]) -> str:
    """SHA-256 over the image's words, high byte first: the image's identity."""
    return hashlib.sha256(b"".join(int(w).to_bytes(2, "big") for w in words)).hexdigest()


@dataclass(frozen=True)
class I2cRequest:
    """Write ``write`` to 7-bit ``address``, then read ``read`` bytes."""

    address: int
    write: tuple[int, ...] = ()
    read: int = 0

    def validate(self) -> "I2cRequest":
        if not isinstance(self.address, int) or isinstance(self.address, bool) \
                or not (I2C_ADDR_MIN <= self.address <= I2C_ADDR_MAX):
            raise RequestError(
                f"I2C address 0x{self.address:02X} is outside the static range "
                f"0x{I2C_ADDR_MIN:02X}..0x{I2C_ADDR_MAX:02X}" if isinstance(self.address, int)
                else f"I2C address {self.address!r} is not an integer"
            )
        if not isinstance(self.write, (list, tuple, bytes, bytearray)):
            raise RequestError("write bytes must be a sequence of integers")
        for i, b in enumerate(self.write):
            if not isinstance(b, int) or isinstance(b, bool) or not (0 <= b <= 0xFF):
                raise RequestError(f"write byte {i} is {b!r}, not 0x00..0xFF")
        if len(self.write) > I2C_WRITE_MAX:
            raise RequestError(
                f"{len(self.write)} write bytes is over the documented maximum of {I2C_WRITE_MAX}"
            )
        if not isinstance(self.read, int) or isinstance(self.read, bool) or not (0 <= self.read <= I2C_READ_MAX):
            raise RequestError(
                f"read length {self.read!r} is outside the documented range 0..{I2C_READ_MAX}"
            )
        return self

    def table_words(self) -> List[int]:
        self.validate()
        words = [_ldi(0, self.address << 1)]
        words += [_ldi(1, b) for b in self.write]
        words.append(_ldi(2, self.read))
        words.append(_ldi(0, (self.address << 1) | 1))
        words += [_ldi(3, 1 if k < self.read - 1 else 0) for k in range(self.read)]
        return words

    def build_image(self) -> Image:
        table = self.table_words()
        code = _template_code(I2C_SRC, I2C_DEFAULT_TABLE)
        if len(code) + len(table) > asm.WORD_COUNT:
            raise RequestError("the request's table does not fit the 256-word store")
        return Image("i2c", code + table, describe(self))


I2C_DEFAULT_REQUEST = I2cRequest(0x50, (0x5A,), 1)
I2C_DEFAULT_TABLE = I2C_DEFAULT_REQUEST.table_words()


@dataclass(frozen=True)
class SwdRequest:
    """Status, connect, read one word, or write ``value``, at word-aligned ``address``."""

    op: str
    address: int | None = None
    value: int | None = None
    csw: int = SWD_CSW_WORD

    def validate(self) -> "SwdRequest":
        if self.op not in ("status", "connect", "read", "write"):
            raise RequestError(f"SWD operation {self.op!r} is not status, connect, read or write")
        if not isinstance(self.csw, int) or isinstance(self.csw, bool) or not (0 <= self.csw <= 0xFFFFFFFF) \
                or self.csw & 0x37 != 0x02:
            raise RequestError(f"SWD CSW {self.csw!r} is not a 32-bit value for word accesses without increment")
        if self.op in ("status", "connect"):
            if self.address is not None or self.value is not None:
                raise RequestError(f"an SWD {self.op} takes no address or value")
            return self
        if self.op == "read" and self.value is not None:
            raise RequestError("an SWD read takes no value")
        if not isinstance(self.address, int) or isinstance(self.address, bool) \
                or not (0 <= self.address <= 0xFFFFFFFF):
            raise RequestError(f"SWD address {self.address!r} is not a 32-bit word address")
        if self.address & 3:
            raise RequestError(f"SWD address 0x{self.address:08X} is not word aligned")
        if self.op == "write" and self.value is None:
            raise RequestError("an SWD write needs a value")
        if self.op == "write" and (not isinstance(self.value, int) or isinstance(self.value, bool)
                                   or not (0 <= self.value <= 0xFFFFFFFF)):
            raise RequestError(f"SWD write value {self.value!r} is not a 32-bit word")
        return self

    def table_words(self) -> List[int]:
        self.validate()
        words = [_ldi(2, 0x9E), _ldi(2, 0xE7), _ldi(3, 0x80)]          # the switch, the reset macro
        # After a line reset the only valid request is a DPIDR read (ARM IHI 0031G, B4.3.3).
        words.append(_ldi(0, SWD_REQ_DPIDR_R))
        if self.op in ("status", "connect"):
            # The DPIDR read skips the full-DP path on a minimal port. On a
            # full port the skip word after ABORT bypasses the other write.
            words.append(_ldi(1, SWD_DPIDR_CHECK_MIN))
            words += self._write(SWD_REQ_ABORT_W, SWD_ABORT_CLEAR_FULL)
            words.append(_ldi(3, 0x87))
            words += self._write(SWD_REQ_ABORT_W, SWD_ABORT_CLEAR_MINIMAL)
            words += self._write(SWD_REQ_SELECT_W, 0)
            if self.op == "connect":
                words += self._write(SWD_REQ_CTRL_W, SWD_POWER_REQUEST)
            words += [_ldi(0, SWD_REQ_CTRL_R), _ldi(1, 0x21)]
            words.append(_ldi(3, 0x00))
            return words
        words.append(_ldi(1, 0xA1))
        words += self._write(SWD_REQ_SELECT_W, 0)
        words += self._write(SWD_REQ_CSW_W, self.csw)                   # CSW.Size is unknown after reset
        words += self._write(SWD_REQ_TAR_W, self.address)
        if self.op == "read":
            words += [_ldi(0, SWD_REQ_DRW_R), _ldi(1, 0xA1), _ldi(0, SWD_REQ_RDBUFF_R), _ldi(1, 0x21)]
        else:
            words += self._write(SWD_REQ_DRW_W, self.value)
            # The write's ACK precedes its payload. A RDBUFF read is not
            # accepted (WAIT / FAULT) until the write completed cleanly.
            words += [_ldi(0, SWD_REQ_RDBUFF_R), _ldi(1, 0xA1)]
        words.append(_ldi(3, 0x00))                                     # the end
        return words

    @staticmethod
    def _write(request: int, value: int) -> List[int]:
        words = [_ldi(0, request), _ldi(1, 0x00)]
        words += [_ldi(2, (value >> (8 * k)) & 0xFF) for k in range(4)]  # LSB first
        words.append(_ldi(3, 0x0C if _even_parity(value) else 0x04))
        return words

    def build_image(self) -> Image:
        table = self.table_words()
        code = _template_code(SWD_SRC, SWD_DEFAULT_TABLE)
        if len(code) + len(table) > asm.WORD_COUNT:
            raise RequestError("the request's table does not fit the 256-word store")
        return Image("swd", code + table, describe(self))


SWD_DEFAULT_REQUEST = SwdRequest("read", 0x20000004)
SWD_DEFAULT_TABLE = SWD_DEFAULT_REQUEST.table_words()


def describe(request) -> str:
    if isinstance(request, I2cRequest):
        w = "".join(f"{b:02X}" for b in request.write) or "-"
        return f"i2c address=0x{request.address:02X} write={w} read={request.read}"
    if request.op in ("status", "connect"):
        return f"swd {request.op}"
    return f"swd {request.op} address=0x{request.address:08X}" + (
        f" value=0x{request.value:08X}" if request.op == "write" else "") + (
        f" csw=0x{request.csw:08X}" if request.csw != SWD_CSW_WORD else "")


# =======================================================================
# Decoding the chip's reply
# =======================================================================


@dataclass(frozen=True)
class Result:
    protocol: str
    data: bytes
    status: int
    image_sha256: str | None = None

    @property
    def word(self) -> int | None:
        """The SWD read's word from its reported slots (LSB first on the wire)."""
        if self.protocol != "swd" or len(self.data) != 32:
            return None  # an I2C read of 32 bytes would not be a word either
        return sum(bit << k for k, bit in enumerate(self.data))

    def summary(self) -> str:
        return f"{self.protocol}: status 0x{self.status:02X} data={' '.join(f'{b:02X}' for b in self.data)}"


def parse_bytes(text: str) -> bytes:
    """Hex pairs, compact or separated by whitespace, commas, colons or dashes."""
    try:
        # Keep byte boundaries when accepting common hex-dump separators.
        # fromhex rejects unknown digits and whitespace inside a byte.
        groups = re.split(r"[,:-]", text)
        if len(groups) > 1 and any(not group.strip() for group in groups):
            raise ValueError("empty byte group")
        return b"".join(bytes.fromhex(group) for group in groups)
    except ValueError as exc:
        raise _frame_error("hex", "malformed", str(exc), b"") from exc


def decode_result(reply: Sequence[int], protocol: str, expect_data: int) -> Result:
    """Decode the strobed reply bytes of one run.

    ``expect_data`` is the number of data bytes the request asks for: the
    I2C read length; ``SWD_READ_SLOTS`` for an SWD read, status or connect (the 33 reported
    slots, which the tool assembles into ``Result.word`` after checking the
    parity); 0 for a write. Raises ``TransactionError`` on a nonzero status
    or a parity mismatch and ``ResultError`` on a truncated or malformed
    frame; a success is returned only with exactly ``expect_data`` data
    bytes and status 0.
    """
    if protocol == "swd" and expect_data not in (0, SWD_READ_SLOTS):
        raise ValueError(
            f"an SWD reply has 0 (write) or {SWD_READ_SLOTS} (read) data slots, not {expect_data}")
    status_names = I2C_STATUS if protocol == "i2c" else SWD_STATUS
    frame = bytes(reply)
    data: List[int] = []
    i = 0
    while i < len(frame):
        tag = frame[i]
        if tag == TAG_DATA:
            if i + 1 >= len(frame):
                raise _frame_error(protocol, "truncated", "a data tag without its byte", frame)
            data.append(frame[i + 1])
            i += 2
        elif tag == TAG_STATUS:
            if i + 1 >= len(frame):
                raise _frame_error(protocol, "truncated", "the status tag without its byte", frame)
            status = frame[i + 1]
            rest = frame[i + 2:]
            if status != 0x00:
                raise TransactionError(
                    protocol, status, status_names.get(status, "unknown status"), frame)
            if len(data) < expect_data:
                raise _frame_error(
                    protocol, "truncated",
                    f"status OK with {len(data)} of {expect_data} data bytes", frame)
            if len(data) > expect_data:
                raise _frame_error(
                    protocol, "malformed",
                    f"{len(data)} data bytes for a request of {expect_data}", frame)
            if rest:
                raise _frame_error(
                    protocol, "malformed", f"{len(rest)} byte(s) after the status pair", frame)
            if protocol == "swd" and expect_data == SWD_READ_SLOTS:
                bits = data
                if any(b not in (0, 1) for b in bits):
                    raise _frame_error(protocol, "malformed", "a reported slot is not a bit", frame)
                word = sum(b << k for k, b in enumerate(bits[:32]))
                if bits[32] != _even_parity(word):
                    raise TransactionError(
                        protocol, SWD_PARITY, SWD_STATUS[SWD_PARITY], frame)
                return Result(protocol, bytes(bits[:32]), status)
            return Result(protocol, bytes(data), status)
        else:
            raise _frame_error(protocol, "malformed", f"unknown tag 0x{tag:02X}", frame)
    raise _frame_error(
        protocol, "truncated",
        f"the reply ended after {len(data)} data byte(s) without a status pair", frame)


def _power_down_pending(ctrl_stat: int) -> bool:
    """True if either acknowledgment is still high after its request cleared."""
    return bool((ctrl_stat & SWD_POWER_ACK) >> 1 & ~ctrl_stat)


def decode_swd_status(reply: Sequence[int]) -> Result:
    """Accept CTRL/STAT only when ``connect`` may write the power requests."""
    frame = bytes(reply)
    result = decode_result(frame, "swd", SWD_READ_SLOTS)
    ctrl_stat = result.word
    assert ctrl_stat is not None  # decode_result checked all 33 slots
    if _power_down_pending(ctrl_stat):
        raise _frame_error("swd", "power-down-pending",
                           f"power-down is not finished (CTRL/STAT {ctrl_stat:#010x}), "
                           "run status again before connect", frame)
    # connect writes CDBGRSTREQ low, which must wait for the ACK (IHI 0031G, B2.4).
    if ctrl_stat & SWD_RESET_REQUEST and not ctrl_stat & SWD_RESET_ACK:
        raise _frame_error("swd", "reset-pending",
                           f"debug reset is not acknowledged yet (CTRL/STAT {ctrl_stat:#010x}), "
                           "run status again before connect", frame)
    return result


def decode_swd_connect(reply: Sequence[int]) -> Result:
    """Check that the DP is powered and ready for single-word transfers."""
    frame = bytes(reply)
    result = decode_result(frame, "swd", SWD_READ_SLOTS)
    ctrl_stat = result.word
    assert ctrl_stat is not None  # decode_result checked all 33 slots
    if ctrl_stat & SWD_STICKY_FLAGS:
        raise _frame_error("swd", "sticky-error",
                           f"sticky error flags set (CTRL/STAT {ctrl_stat:#010x}), "
                           "run status, then connect", frame)
    # connect writes this request low, so it must not read back set. Another
    # connect could withdraw it before its ACK; status waits for that.
    if ctrl_stat & SWD_RESET_REQUEST:
        raise _frame_error("swd", "reset-request",
                           f"a debug reset is requested (CTRL/STAT {ctrl_stat:#010x}), "
                           "run status until it succeeds, then connect", frame)
    if ctrl_stat & SWD_TRANSFER_CONTROLS:
        raise _frame_error("swd", "transfer-controls",
                           f"unexpected transfer controls (CTRL/STAT {ctrl_stat:#010x}). "
                           "Expected ORUNDETECT, TRNMODE and TRNCNT to be zero. "
                           "Run status until it succeeds, then connect", frame)
    # An ACK may still be high after its request clears during power-down;
    # another connect would raise that request too early (IHI 0031G, B2.3.2).
    required_power = SWD_POWER_REQUEST | SWD_POWER_ACK
    if ctrl_stat & required_power != required_power:
        advice = ("run status until it succeeds, then connect"
                  if _power_down_pending(ctrl_stat) else "connect again")
        raise _frame_error("swd", "power-pending",
                           f"power is not on yet (CTRL/STAT {ctrl_stat:#010x}), {advice}", frame)
    return result


# =======================================================================
# CLI
# =======================================================================


def _int(text: str) -> int:
    try:
        return int(text, 0) if text.lower().startswith("0x") or text.isdigit() or text.startswith("-") else int(text, 16)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from exc


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="assemble and check both firmware templates")
    sub = ap.add_subparsers(dest="cmd", required=False)

    number_help = "Use decimal for digit-only numbers (50 is decimal) and a 0x prefix for hex (0x50)."
    i2c = sub.add_parser("i2c", epilog=number_help, help="build the image for an I2C write-then-read request")
    i2c.add_argument("--address", type=_int, required=True, help="7-bit address 0x08..0x77")
    i2c.add_argument("--write", type=_int, nargs="*", default=[], help="write bytes (0..16)")
    i2c.add_argument("--read", type=_int, default=0, help="read length (0..16)")
    i2c.add_argument("--out", type=Path, help="write the image here (default: stdout)")

    swd = sub.add_parser("swd", epilog=number_help, help="build the image for an SWD word access")
    swd.add_argument("op", choices=["status", "connect", "read", "write"])
    swd.add_argument("--address", type=_int, help="word-aligned 32-bit address (read and write)")
    swd.add_argument("--value", type=_int, help="the word to write")
    swd.add_argument("--csw", type=_int, default=SWD_CSW_WORD,
                     help="access port CSW for the read or write (default 0x%(default)08X, usual for a Cortex-M)")
    swd.add_argument("--out", type=Path, help="write the image here (default: stdout)")

    dec = sub.add_parser("decode", epilog="Reply bytes are hexadecimal. The read length uses decimal or 0x-prefixed hex.",
                         help="decode the chip's strobed reply")
    dec.add_argument("protocol", choices=["i2c", "swd"])
    dec.add_argument("--read", type=_int, help="i2c: the request's read length")
    dec.add_argument("--op", choices=["status", "connect", "read", "write"], help="swd: the request's operation")
    dec.add_argument("--bytes", help="the reply bytes, hex ('01 b4 02 00')")
    dec.add_argument("--input", type=Path, help="a file of reply bytes, hex or raw")
    return ap


def _write_image(image: Image, out: Path | None) -> None:
    text = image.render()
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8")
    sys.stderr.write(json.dumps({
        "protocol": image.protocol, "request": image.request,
        "words": len(image.words), "image_sha256": image.sha256}) + "\n")


def _reply_bytes(args) -> bytes:
    """The reply bytes: hex text from --bytes, or a file (--input) of hex
    text or raw bytes."""
    if args.input is not None:
        raw = args.input.read_bytes()
        if raw and all(32 <= b <= 126 or b in (9, 10, 13) for b in raw):
            return parse_bytes(raw.decode("ascii"))
        return raw
    if args.bytes is None:
        raise SystemExit("give the reply with --bytes or --input")
    return parse_bytes(args.bytes)


def check_templates() -> int:
    ok = True
    for src, default in (
        (I2C_SRC, I2C_DEFAULT_TABLE),
        (SWD_SRC, SWD_DEFAULT_TABLE),
    ):
        try:
            code = _template_code(src, default)
            words = code + default
            print(f"OK: {src.stem}: {len(words)} words, table at 0x{len(code):02X}, "
                  f"image sha256 {image_digest(words)}")
        except (asm.AsmError, OSError, RuntimeError) as exc:
            print(f"STALE: {exc}")
            ok = False
    return 0 if ok else 3


def main(argv: List[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.check:
        return check_templates()
    if args.cmd is None:
        ap.print_help()
        return 2
    try:
        if args.cmd == "i2c":
            image = I2cRequest(args.address, tuple(args.write), args.read).build_image()
        elif args.cmd == "swd":
            image = SwdRequest(args.op, args.address, args.value, args.csw).build_image()
        else:
            reply = _reply_bytes(args)
            if args.protocol == "i2c":
                if args.read is None:
                    raise SystemExit("decode i2c needs --read (the request's read length)")
                result = decode_result(reply, "i2c", args.read)
            else:
                if args.op is None:
                    raise SystemExit("decode swd needs --op (the request's operation)")
                if args.op == "status":
                    result = decode_swd_status(reply)
                elif args.op == "connect":
                    result = decode_swd_connect(reply)
                else:
                    result = decode_result(reply, "swd", 0 if args.op == "write" else SWD_READ_SLOTS)
            print(result.summary() + (f" word={result.word:#010x}" if result.word is not None else ""))
            return 0
        _write_image(image, args.out)
    except RequestError as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return 2
    except ResultError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    except (asm.AsmError, OSError, RuntimeError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
