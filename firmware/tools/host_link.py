#!/usr/bin/env python3
"""Host frame builder, reply decoder, and pin-ownership tracker for `host_supervisor.asm` (#944).

Implements the host side of Engine 0's live two-wire stop-and-wait UART
control link on Tiny Tapeout USB-UART Option B (`ui_in[1]` RX into the chip,
`uo_out[0]` TX out of the chip) at **50 core clock cycles per bit** (8N1,
1,000,000 baud at the target 50 MHz core clock):

Request wire formats (all bytes 8N1, LSB-first):
  1. Short command frame (7 bytes, opcodes `0x0..0x5`):
       `0xA5 | CMD | ~CMD | ARG0 | ARG1 | CRC_HI | CRC_LO`
     where `CMD = ((target & 0x3) << 4) | (opcode & 0xF)`, `~CMD = CMD ^ 0xFF`,
     and `(CRC_HI << 8) | CRC_LO = CRC-16/XMODEM(CMD || ~CMD || ARG0 || ARG1)`.

  2. Streamed program-memory load frame (`7 + 2*N` bytes, opcode `0x6`, `N in 1..256`):
       `0xA5 | CMD | ~CMD | (N-1) | ~(N-1) | W0_HI | W0_LO | ... | W_{N-1}_LO | CRC_HI | CRC_LO`
     where `(CRC_HI << 8) | CRC_LO` is the `CRC-16/XMODEM` (`poly=0x1021`,
     `init=0x0000`, `refin=false`, `xorout=0x0000`) over every byte after `0xA5`
     (`CMD || ~CMD || (N-1) || ~(N-1) || 2N word bytes`), verified on-chip in
     Engine 0 via DR 0015 P1 (`WCTL CRC_BYTE`).

Reply wire format (3 bytes, 8N1 at 50 core cycles/bit):
  `VERDICT | STATUS_BYTE | DATA_BYTE`
    - `VERDICT`: `0x06` (`ACK`) or `0x15` (`NAK`)
    - `STATUS_BYTE`: live `RCTL ENG_CTRL` (`{cfg_target_eng[1:0], 2'b00, eng_run_mask[3:0]}`),
      except for `OP_MBOX_RECV` (`0x5`) where `STATUS_BYTE` is pre-pop `RCTL MBOX_STATUS`
      (`bit 7 = mbox_valid[0]`, `bits [3:0] = mbox_valid[3:0]`).
    - `DATA_BYTE`:
      * `OP_PING`, `OP_STOP`, `OP_START`, `OP_MBOX_SEND`: live `RCTL MBOX_STATUS`
      * `OP_SET_MASKS`: Engine 0's remaining `RCTL PIN_UO_MASK` (`uo_mask_0`)
      * `OP_LOAD_WORDS`: target SRAM's low CRC byte `RCTL SEC_PM_LO`
      * `OP_MBOX_RECV`: byte popped from Engine 0's inbox (`0x00` if empty)
      * `NAK` (`0x15`): `ERR_BAD_COMP (0xE1)`, `ERR_BAD_CMD (0xE2)`, or `ERR_BAD_CRC (0xE3)`

Pin-mask safety contract (DR 0027 / #944 Curator note #2):
  - **On-chip firmware (`host_supervisor.asm`)** rejects any target outside `1..3`
    on secondary-engine operations and rejects any `OP_SET_MASKS` with
    `uo_mask & HOST_TX_UO_MASK (0x01) != 0`, guaranteeing Engine 0 never loses
    its `uo_out[0]` UART TX reply pin.
  - **Host helper (`HostSupervisorClient`)** additionally tracks each secondary
    engine's `(uo_mask, uio_mask, running)` state and refuses mask assignments
    that overlap any running sibling engine's pins (since DR 0027's `RCTL
    PIN_UO_MASK` / `PIN_UIO_MASK` returns only the caller's own mask, Engine 0
    cannot read which pins a sibling owns).

Zero dependencies beyond the Python 3 standard library.
"""

from __future__ import annotations

import binascii
from dataclasses import dataclass

# Physical link constants (kept in one place for #865 / DR 0030 / DR 0010)
HOST_RX_PORT = "ui_in"
HOST_RX_BIT = 1
HOST_RX_MASK = 1 << HOST_RX_BIT  # 0x02

HOST_TX_PORT = "uo_out"
HOST_TX_BIT = 0
HOST_TX_UO_MASK = 1 << HOST_TX_BIT  # 0x01 (reserved by Engine 0!)


HOST_BIT_CYCLES = 50  # 1,000,000 baud at target 50 MHz core clock
TARGET_CLK_HZ = 50_000_000

# Framing & verdict constants
SYNC_BYTE = 0xA5
ACK_BYTE = 0x06
NAK_BYTE = 0x15
REPLY_LEN = 3

# Opcodes (CMD[3:0])
OP_PING = 0x0
OP_STOP = 0x1
OP_START = 0x2
OP_SET_MASKS = 0x3
OP_MBOX_SEND = 0x4
OP_MBOX_RECV = 0x5
OP_LOAD_WORDS = 0x6

# On-chip NAK error codes
ERR_BAD_COMP = 0xE1
ERR_BAD_CMD = 0xE2
ERR_BAD_CRC = 0xE3


def crc16_xmodem(data: bytes) -> int:
    """CRC-16/XMODEM (poly 0x1021, init 0x0000, refin=false, xorout=0x0000)."""
    return binascii.crc_hqx(data, 0x0000)


def _validate_target(target: int, *, allow_zero: bool = False) -> None:
    lo = 0 if allow_zero else 1
    if not isinstance(target, int) or isinstance(target, bool) or not (lo <= target <= 3):
        raise ValueError(f"target must be an integer in {lo}..3, got {target!r}")


def _validate_u8(val: int, name: str) -> None:
    if not isinstance(val, int) or isinstance(val, bool) or not (0 <= val <= 0xFF):
        raise ValueError(f"{name} must be an integer in 0x00..0xFF, got {val!r}")


def build_short_frame(target: int, opcode: int, arg0: int = 0, arg1: int = 0) -> bytes:
    """Build a 7-byte short command frame `[0xA5, CMD, ~CMD, ARG0, ARG1, CRC_HI, CRC_LO]`."""
    _validate_target(target, allow_zero=True)
    if not (0 <= opcode <= 0x0F) or opcode == OP_LOAD_WORDS:
        raise ValueError(f"invalid short-frame opcode {opcode!r}")
    _validate_u8(arg0, "arg0")
    _validate_u8(arg1, "arg1")
    cmd = ((target & 0x03) << 4) | (opcode & 0x0F)
    body = bytes([cmd, cmd ^ 0xFF, arg0, arg1])
    crc = crc16_xmodem(body)
    return bytes([SYNC_BYTE]) + body + bytes([(crc >> 8) & 0xFF, crc & 0xFF])


def build_ping_frame(target: int = 0) -> bytes:
    _validate_target(target, allow_zero=True)
    return build_short_frame(target, OP_PING, 0x00, 0x00)


def build_stop_frame(target: int) -> bytes:
    _validate_target(target, allow_zero=False)
    return build_short_frame(target, OP_STOP, 0x00, 0x00)


def build_start_frame(target: int) -> bytes:
    _validate_target(target, allow_zero=False)
    return build_short_frame(target, OP_START, 0x00, 0x00)


def build_set_masks_frame(
    target: int,
    uo_mask: int,
    uio_mask: int,
    *,
    check_safety: bool = True,
) -> bytes:
    if check_safety:
        _validate_target(target, allow_zero=False)
    else:
        _validate_target(target, allow_zero=True)
    _validate_u8(uo_mask, "uo_mask")
    _validate_u8(uio_mask, "uio_mask")
    if check_safety and (uo_mask & HOST_TX_UO_MASK):
        raise ValueError(
            f"uo_mask 0x{uo_mask:02X} overlaps HOST_TX_UO_MASK (0x{HOST_TX_UO_MASK:02X}, "
            "Engine 0's uo_out[0] UART TX reply pin)"
        )
    return build_short_frame(target, OP_SET_MASKS, uo_mask, uio_mask)


def build_mbox_send_frame(target: int, data: int) -> bytes:
    _validate_target(target, allow_zero=False)
    _validate_u8(data, "data")
    return build_short_frame(target, OP_MBOX_SEND, data, 0x00)


def build_mbox_recv_frame(target: int = 0) -> bytes:
    _validate_target(target, allow_zero=True)
    return build_short_frame(target, OP_MBOX_RECV, 0x00, 0x00)


def build_load_words_frame(
    target: int,
    words: list[int] | tuple[int, ...],
    *,
    check_safety: bool = True,
) -> bytes:
    """Build a streamed `OP_LOAD_WORDS` frame for `1..256` 16-bit program words."""
    if check_safety:
        _validate_target(target, allow_zero=False)
    else:
        _validate_target(target, allow_zero=True)
    n = len(words)
    if not (1 <= n <= 256):
        raise ValueError(f"words length must be in 1..256, got {n}")
    payload = bytearray()
    for idx, w in enumerate(words):
        if not isinstance(w, int) or isinstance(w, bool) or not (0 <= w <= 0xFFFF):
            raise ValueError(f"word[{idx}]={w!r} is not a 16-bit unsigned integer")
        payload.append((w >> 8) & 0xFF)
        payload.append(w & 0xFF)
    cmd = ((target & 0x03) << 4) | OP_LOAD_WORDS
    count_m1 = n - 1
    body = bytes([cmd, cmd ^ 0xFF, count_m1, count_m1 ^ 0xFF]) + bytes(payload)
    crc = crc16_xmodem(body)
    return bytes([SYNC_BYTE]) + body + bytes([(crc >> 8) & 0xFF, crc & 0xFF])


@dataclass(frozen=True)
class HostReply:
    """Decoded 3-byte supervisor reply `[VERDICT, STATUS_BYTE, DATA_BYTE]`."""

    verdict: int
    status_byte: int
    data_byte: int

    @property
    def ok(self) -> bool:
        return self.verdict == ACK_BYTE

    @property
    def eng_run_mask(self) -> int:
        return self.status_byte & 0x0F

    @property
    def cfg_target_eng(self) -> int:
        return (self.status_byte >> 6) & 0x03

    @property
    def mbox_inbox0_valid(self) -> bool:
        return bool(self.status_byte & 0x80)


def parse_reply(raw: bytes) -> HostReply:
    """Decode a 3-byte `[VERDICT, STATUS_BYTE, DATA_BYTE]` reply from Engine 0."""
    if len(raw) != REPLY_LEN:
        raise ValueError(f"expected {REPLY_LEN}-byte reply, got {len(raw)} byte(s)")
    verdict, status_b, data_b = raw[0], raw[1], raw[2]
    if verdict not in (ACK_BYTE, NAK_BYTE):
        raise ValueError(f"unexpected reply verdict byte 0x{verdict:02X} (expected 0x06 or 0x15)")
    return HostReply(verdict=verdict, status_byte=status_b, data_byte=data_b)


class HostSupervisorClient:
    """Stateful host helper tracking running secondary engines and pin masks.

    Use one client from reset. Send the returned frame, then pass its parsed
    reply to observe() before building another command.

    Because DR 0027's `RCTL PIN_UO_MASK` / `PIN_UIO_MASK` returns only the
    caller's own mask, Engine 0 cannot read which pins a sibling owns. This
    client enforces on the host side that:
      1. `uo_out[0]` (`HOST_TX_UO_MASK = 0x01`) stays owned by Engine 0.
      2. A `set_masks(target, ...)` call never steals pins owned by another
         currently running secondary engine.
      3. `load_words(target, ...)` is only issued while `target` is stopped.
    """

    def __init__(self) -> None:
        self._run_mask = 0x01
        self._pending: bytes | None = None
        self._uo_masks: dict[int, int] = {1: 0x00, 2: 0x00, 3: 0x00}
        self._uio_masks: dict[int, int] = {1: 0x00, 2: 0x00, 3: 0x00}

    def _request(self, frame: bytes) -> bytes:
        if self._pending is not None:
            raise RuntimeError("observe the outstanding reply before sending another command")
        self._pending = frame
        return frame

    def observe(self, reply: HostReply) -> None:
        """Complete the outstanding command using its supervisor reply."""
        frame = self._pending
        if frame is None:
            raise RuntimeError("no outstanding command for this reply")
        opcode = frame[1] & 0x0F
        # Every NAK carries ENG_CTRL. Only a successful mailbox pop carries
        # MBOX_STATUS in the same byte instead.
        if not reply.ok or opcode != OP_MBOX_RECV:
            self._run_mask = reply.eng_run_mask
        if reply.ok and opcode == OP_SET_MASKS:
            target = frame[1] >> 4
            uo_mask, uio_mask = frame[3:5]
            for engine in self._uo_masks:
                self._uo_masks[engine] &= ~uo_mask
                self._uio_masks[engine] &= ~uio_mask
            self._uo_masks[target] = uo_mask
            self._uio_masks[target] = uio_mask
        self._pending = None

    def ping(self, target: int = 0) -> bytes:
        return self._request(build_ping_frame(target))

    def stop(self, target: int) -> bytes:
        return self._request(build_stop_frame(target))

    def start(self, target: int) -> bytes:
        return self._request(build_start_frame(target))

    def set_masks(self, target: int, uo_mask: int, uio_mask: int) -> bytes:
        _validate_target(target, allow_zero=False)
        _validate_u8(uo_mask, "uo_mask")
        _validate_u8(uio_mask, "uio_mask")
        for sib in (1, 2, 3):
            if sib == target or not (self._run_mask & (1 << sib)):
                continue
            uo_hit = uo_mask & self._uo_masks[sib]
            if uo_hit:
                raise ValueError(
                    f"uo_mask 0x{uo_mask:02X} for Engine {target} steals active uo_out "
                    f"bit(s) 0x{uo_hit:02X} from running sibling Engine {sib}"
                )
            uio_hit = uio_mask & self._uio_masks[sib]
            if uio_hit:
                raise ValueError(
                    f"uio_mask 0x{uio_mask:02X} for Engine {target} steals active uio "
                    f"bit(s) 0x{uio_hit:02X} from running sibling Engine {sib}"
                )
        frame = build_set_masks_frame(target, uo_mask, uio_mask, check_safety=True)
        return self._request(frame)

    def load_words(self, target: int, words: list[int] | tuple[int, ...]) -> bytes:
        _validate_target(target, allow_zero=False)
        if self._run_mask & (1 << target):
            raise ValueError(
                f"Engine {target} is currently running; call stop({target}) before load_words()"
            )
        return self._request(build_load_words_frame(target, words, check_safety=True))

    def mbox_send(self, target: int, data: int) -> bytes:
        return self._request(build_mbox_send_frame(target, data))

    def mbox_recv(self) -> bytes:
        return self._request(build_mbox_recv_frame(0))
