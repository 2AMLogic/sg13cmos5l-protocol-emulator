"""Independent, table-driven instruction-set simulator (ISS) for the
protocol-emulator ISA (issue #152; verification-plan section 4.1).

This is the ISA-level golden model that `verification/test_isa_lockstep.py`
compares, cycle by cycle, against `src/protocol_core.v`.  It is written
from two records, and from nothing else:

* DR 0001, `spec/decision-records/0001-isa.md`: the 16-opcode table
  ("Encoding"), the register and pin model, the port table, the 1-cycle /
  `WAIT imm8` = `imm8 + 1` cycle column, "`HALT` ... core idles until
  reset", and the two reserved no-op I/O encodings;
* DR 0012, `spec/decision-records/0012-control-space-and-runtime-pin-direction.md`:
  section 1 (`WCTL`/`RCTL` are `OUT` port 00 / `IN` port 10 with the index
  `k` in imm8), section 2 (the register map and its fixed 1- or 2-cycle
  costs, "Pin mode, per `uio[n]`", "Program-memory timing", reset values)
  and the table of "Points the first RTL build had to choose" (HW_ID
  0x01, CRC byte order, what clears the CRC, read-only / write-only /
  unassigned behaviour, the `BOOT_STATUS` value after a serial load);
* DR 0015, `spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md`,
  with the index map and step equations its 2026-10-10 dated note (issue
  #208) records for P1 (CRC / LFSR step, 0x10-0x15) and P2 (NRZI + bit
  stuffing, 0x16-0x19).  The CRC and line state are internal: no trace
  field shows them, so the lockstep sees them only through `RCTL` reads
  into a register, which it compares on every edge;
* DR 0037, `spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md`:
  four program pages per engine, the shared buffer and the cycle counter
  (0x20-0x29).  The buffer is modelled by its stated timing rules, not by its
  memory port: a program that breaks one raises `ModelError`.

It imports nothing from `rtl/`, `firmware/tools/asm.py` or any other
`verification/*.py` bench, and no Verilog was transcribed: decoding and
flag logic are restated from the DR text.  It is a pure-Python module (no
simulator, no cocotb), so its own unit tests
(`verification/test_isa_model.py`) run anywhere.

Machine model and the trace
---------------------------
The model executes one *clock edge* per `Machine.step()` and returns the
architectural state visible after that edge -- a `Row`.  Edge numbers
count from the edge on which the serial load phase ends (the MODE-drop
edge is edge 0, whose state is the freshly-reset machine: `Machine()` is
row 0).  Cycle structure, with the DR that states it:

* **Run-phase entry (DR 0005 amendment, quoted in DR 0001's note):** the
  first edge after entry only primes the fetch (nothing executes); the
  instruction at address 0 executes on the second edge.  A one-time +1
  cycle per reset.
* **Instruction cost (DR 0001 table, DR 0012 section 2):** an instruction
  of cost n occupies n consecutive edges.  Its architectural effects
  (registers, flags, pin registers, control registers, and the PC
  update) become visible at the END of its last edge; during the first
  n-1 edges the visible state is unchanged and the PC holds the
  instruction's own address (a stall).  That is what "`WAIT imm8`: stall
  `imm8 + 1` cycles" and "the 2 entries mean one fetch stall" say at the
  architectural level.  Internal bookkeeping that is not visible in the
  trace (when exactly `PM_ADDR` increments inside a two-cycle access) is
  committed with the rest, at the end.
* **`HALT`:** retires in 1 cycle; afterwards every visible field holds.
* **Inputs:** `IN` samples its port as it is on the edge it retires on
  (DR 0001, "Sample on edge"); `step(ui_in, uio_in)` is told the pin
  values present on that edge.  `OUT` updates the pin register at the
  retiring edge, so the pin changes in the row of that edge.
* **Execution entry:** programs are loaded over the serial load phase and
  run from program memory.  The boot ROM fetch source, warm start and the
  SPI boot path (DR 0013 layer 2) are OUT OF SCOPE and not modelled;
  `BOOT_STATUS` therefore reads 0x01 (serial load completed, not fetching
  from the ROM), as DR 0012's choice table states for a serial load.

Open details: where DR 0001 is silent this model does not copy the RTL
silently; it names the choice.  See `OPEN_DETAILS` below -- the bench
reports any mismatch that touches one of them as such, and never relaxes
the spec to make it pass.  All four are now ruled by DR 0016
(`spec/decision-records/0016-isa-flag-and-shift-details.md`, issue #203),
which is Proposed, not ratified (issue #44); each label cites its ruling.

The opcode table (`OPCODES`) and the control-register table (`CONTROL`)
are data.  A future decision record that adds an encoding is a row in
one of them plus a record; a bench failure on the new RTL behaviour is
the signal that the table was not updated.
"""

from __future__ import annotations

from collections import namedtuple

# ---------------------------------------------------------------------------
# Open details (DR 0001's text is silent or ambiguous).  Each is a named,
# labelled choice, not a silent copy of the RTL.  `tag` is what a Row/event
# carries.  DR 0016 (issue #203) rules all four, each as modelled here; it is
# Proposed, not ratified (issue #44), so the labels say "proposed ruling".
# The keys are stable: benches and records cite them.
# ---------------------------------------------------------------------------
OPEN_DETAILS = {
    "sub-c-polarity": (
        "DR 0001 says SUB 'sets Z, C' and does not define the polarity of C.  "
        "DR 0016 Ruling 1 (Proposed): C is a BORROW, C=1 when minuend < "
        "subtrahend (unsigned), bit 8 of the 9-bit difference; any later "
        "instruction that reads C uses this definition.  rtl/protocol_core.v "
        "implements the same.  Not yet ratified (issue #44)."
    ),
    "shf-z": (
        "DR 0001's prose lists SHF among the instructions that write the "
        "flag register, but its opcode table gives only 'shifted-out bit -> "
        "C'.  DR 0016 Ruling 2 (Proposed): SHF writes C and leaves Z "
        "unchanged."
    ),
    "logic-c": (
        "AND/OR/XOR 'set Z' (DR 0001 table) and C is not mentioned.  DR 0016 "
        "Ruling 3 (Proposed): C is left unchanged."
    ),
    "shf-fill": (
        "DR 0001 says 'shift Rd by 1' and does not name the fill bit.  DR 0016 "
        "Ruling 4 (Proposed): a logical shift, 0 fills the vacated bit in both "
        "directions (DR 0001's 2026-10-10 dated note already relies on it)."
    ),
}

SUB_C_POLARITY = "borrow"  # DR 0016 Ruling 1 ('sub-c-polarity'): 'borrow' | 'carry'

# ---------------------------------------------------------------------------
# Constants from the DRs.
# ---------------------------------------------------------------------------
PAGE_WORDS = 256           # DR 0001: 8-bit PC, so a program sees one page at a time
WORDS = 4 * PAGE_WORDS     # DR 0037: four pages per engine
NREGS = 4                  # DR 0001: R0..R3
HW_ID_VALUE = 0x01         # DR 0012 choice table: HW_ID reads 0x01
BOOT_STATUS_SERIAL = 0x01  # DR 0012: bit 0 = a serial load completed; bit 1 (boot ROM) out of scope

PORT_UI_IN, PORT_UIO_IN, PORT_UO_OUT, PORT_UIO_OUT = 0, 1, 2, 3  # DR 0001 port table

CRC_POLY = 0x1021  # DR 0012: CRC-16/XMODEM, init 0x0000, high byte of a word first


class ModelError(Exception):
    """The program did something the model cannot define (fetch of a word
    that was never loaded or written, ...).  A generator bug, not a pass."""


# ---------------------------------------------------------------------------
# CRC-16/XMODEM, bit by bit (own implementation; the unit tests check it
# against binascii.crc_hqx).
# ---------------------------------------------------------------------------
def crc16_update_byte(crc: int, byte: int) -> int:
    crc ^= (byte & 0xFF) << 8
    for _ in range(8):
        crc = ((crc << 1) ^ CRC_POLY) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def crc16_update_word(crc: int, word: int) -> int:
    """High byte first (DR 0012 choice table)."""
    return crc16_update_byte(crc16_update_byte(crc, word >> 8), word & 0xFF)


def crc16_words(words, crc: int = 0) -> int:
    for w in words:
        crc = crc16_update_word(crc, w)
    return crc


# ---------------------------------------------------------------------------
# Effects.  Each takes (machine, ins, ui_in, uio_in) and returns
# (cost, writes, info).  `writes` is a list of visible/internal state
# updates applied at the end of the instruction's last edge.
#   ("reg", i, v) ("pc", v) ("z", v) ("c", v, tag) ("uo", v) ("uio", v)
#   ("dir", v) ("od", v) ("pm_addr", v) ("pm_hi", v) ("pm_lo", v)
#   ("pm", addr, word) ("crc_clear",) ("halt",) ("set", attr, value)
# `ins` is an Ins (decoded fields).  No effect touches state directly.
# ---------------------------------------------------------------------------
Ins = namedtuple("Ins", "word op rd rs imm")


def decode(word: int) -> Ins:
    """DR 0001 'Encoding': [15:12] opcode, [11:10] Rd, [9:8] Rs/port, [7:0] imm8."""
    return Ins(word, (word >> 12) & 0xF, (word >> 10) & 3, (word >> 8) & 3, word & 0xFF)


def _fx_nop(m, i, ui, uio):
    return 1, [], {}


def _fx_ldi(m, i, ui, uio):
    return 1, [("reg", i.rd, i.imm)], {}


def _fx_mov(m, i, ui, uio):
    return 1, [("reg", i.rd, m.regs[i.rs])], {}


def _fx_add(m, i, ui, uio):
    s = m.regs[i.rd] + m.regs[i.rs]
    r = s & 0xFF
    return 1, [("reg", i.rd, r), ("z", int(r == 0)), ("c", s >> 8, "add")], \
        {"c": s >> 8, "z": int(r == 0)}


def _fx_sub(m, i, ui, uio):
    a, b = m.regs[i.rd], m.regs[i.rs]
    r = (a - b) & 0xFF
    borrow = int(a < b)
    c = borrow if SUB_C_POLARITY == "borrow" else 1 - borrow
    return 1, [("reg", i.rd, r), ("z", int(r == 0)), ("c", c, "sub")], \
        {"c": c, "z": int(r == 0), "borrow": borrow}


def _logic(fn):
    def fx(m, i, ui, uio):
        r = fn(m.regs[i.rd], m.regs[i.rs]) & 0xFF
        return 1, [("reg", i.rd, r), ("z", int(r == 0))], {"z": int(r == 0)}
    return fx


def _fx_shf(m, i, ui, uio):
    v = m.regs[i.rd]
    left = i.rs & 1  # DR 0001: dir bit in Rs[0]: 0 = right, 1 = left
    if left:
        r, out = (v << 1) & 0xFF, (v >> 7) & 1
    else:
        r, out = v >> 1, v & 1
    return 1, [("reg", i.rd, r), ("c", out, "shf")], {"left": left, "out": out}


def _fx_in(m, i, ui, uio):
    port = i.rs
    if port == PORT_UI_IN:
        return 1, [("reg", i.rd, ui & 0xFF)], {"port": port}
    if port == PORT_UIO_IN:
        return 1, [("reg", i.rd, uio & 0xFF)], {"port": port}
    if port == PORT_UO_OUT:  # DR 0012: RCTL Rd, k
        return _rctl(m, i)
    return 1, [], {"port": port, "noop": True}  # IN port 11: reserved 1-cycle no-op


def _fx_out(m, i, ui, uio):
    port, src = i.rs, m.regs[i.rd]  # OUT: source register rides [11:10]
    if port == PORT_UO_OUT:
        return 1, [("uo", src)], {"port": port}
    if port == PORT_UIO_OUT:
        return 1, [("uio", src)], {"port": port}
    if port == PORT_UI_IN:  # DR 0012: WCTL k, Rs
        return _wctl(m, i)
    return 1, [], {"port": port, "noop": True}  # OUT port 01: reserved 1-cycle no-op


def _fx_wait(m, i, ui, uio):
    return i.imm + 1, [], {"n": i.imm}


def _fx_jmp(m, i, ui, uio):
    return 1, [("pc", i.imm)], {}


def _fx_bz(m, i, ui, uio):
    taken = m.z == 1
    return 1, [("pc", i.imm)] if taken else [], {"taken": taken}


def _fx_bnz(m, i, ui, uio):
    taken = m.z == 0
    return 1, [("pc", i.imm)] if taken else [], {"taken": taken}


def _fx_halt(m, i, ui, uio):
    return 1, [("halt",)], {}


# ---------------------------------------------------------------------------
# DR 0001 'Encoding' table, as data.
#   (opcode, mnemonic, operand form, effect)
# ---------------------------------------------------------------------------
Op = namedtuple("Op", "code mnemonic form effect")

OPCODES = (
    Op(0x0, "NOP", "none", _fx_nop),
    Op(0x1, "LDI", "rd,imm8", _fx_ldi),
    Op(0x2, "MOV", "rd,rs", _fx_mov),
    Op(0x3, "ADD", "rd,rs", _fx_add),
    Op(0x4, "SUB", "rd,rs", _fx_sub),
    Op(0x5, "AND", "rd,rs", _logic(lambda a, b: a & b)),
    Op(0x6, "OR", "rd,rs", _logic(lambda a, b: a | b)),
    Op(0x7, "XOR", "rd,rs", _logic(lambda a, b: a ^ b)),
    Op(0x8, "SHF", "rd,dir", _fx_shf),
    Op(0x9, "IN", "rd,port", _fx_in),
    Op(0xA, "OUT", "port,rs", _fx_out),
    Op(0xB, "WAIT", "imm8", _fx_wait),
    Op(0xC, "JMP", "imm8", _fx_jmp),
    Op(0xD, "BZ", "imm8", _fx_bz),
    Op(0xE, "BNZ", "imm8", _fx_bnz),
    Op(0xF, "HALT", "none", _fx_halt),
)
BY_CODE = {o.code: o for o in OPCODES}
BY_MNEMONIC = {o.mnemonic: o for o in OPCODES}
assert len(OPCODES) == 16 and sorted(BY_CODE) == list(range(16))


# ---------------------------------------------------------------------------
# DR 0012 section 2, the register map, as data.
#   name, readable, writable, read cost, write cost
# plus read / write semantics as small functions over the machine.
# ---------------------------------------------------------------------------
Ctl = namedtuple("Ctl", "k name readable writable rcost wcost read write")


def _r_attr(attr):
    return lambda m: (getattr(m, attr), [])


def _w_attr(wname):
    return lambda m, v: [(wname, v)]


def _r_pm_hi(m):
    # R: read PM[PM_ADDR], return the high byte, latch the low byte.
    word = m.pm_read(m.pm_full_addr)
    return word >> 8, [("pm_lo", word & 0xFF)]


def _r_pm_lo(m):
    # R: return the latched low byte, then PM_ADDR++.
    return m.pm_lo, [("pm_addr", (m.pm_addr + 1) & 0xFF)]


def _w_pm_lo(m, v):
    # W: commit {HI, LO} to PM[PM_ADDR], then PM_ADDR++.
    word = (m.pm_hi << 8) | v
    return [("pm", m.pm_full_addr, word), ("pm_addr", (m.pm_addr + 1) & 0xFF)]


def _w_run(m, v):
    # RUN: switch the fetch source to program memory, PC <- Rs, and enter the
    # page PM_PAGE[5:4] names (DR 0037).
    return [("pc", v), ("ext", "run", 0)]


# ---------------------------------------------------------------------------
# DR 0037 + DR 0039: program pages, dual shared buffers, 24-bit cycle counter,
# dual pin-change capture writers, and prescaled response-window / contention
# monitor. One object per chip. `clock()` is one edge; reads see state before it.
# ---------------------------------------------------------------------------
class _SharedBufferState:
    def __init__(self):
        self.writer = self.reader = 0
        self.wnext = self.rptr = self.hi = 0
        self.mem = {}              # address -> (word, edge it was stored in the memory)
        self.pending = None        # (address, word)
        self.moved = False
        self.last_store = None
        self.rptr_edge = None
        self.cap_mode = 0
        self.cap_src = 0
        self.cap_w1_due = False
        self.cap_ovf = False
        self.cap_drain = False
        self.cap_mask = 0
        self.cap_prev = 0
        self.cap_seen = 0
        self.cap_w1_word = 0
        self.cap_rec_addr = 0
        self.msg_count = 0

    def __eq__(self, other):
        return isinstance(other, _SharedBufferState) and self.__dict__ == other.__dict__

    @property
    def wptr(self):
        if self.pending and not self.moved:
            return self.cap_rec_addr if self.cap_drain else self.pending[0]
        return self.wnext

    @property
    def cap_cfg_byte(self):
        busy = int(bool(self.pending) or self.cap_w1_due)
        return (busy << 7) | (int(self.cap_ovf) << 6) | (self.cap_src << 2) | self.cap_mode

    def word(self, t):
        if not self.mem:
            return 0
        if self.rptr_edge is not None and t - self.rptr_edge < 4:
            raise ModelError("BUF_HI/BUF_LO read less than 4 cycles after the read pointer moved")
        if self.rptr not in self.mem:
            raise ModelError(f"read of buffer word {self.rptr:#05x} that was never stored")
        word, edge = self.mem[self.rptr]
        if t - edge < 3:
            raise ModelError("buffer word read too soon after it was stored")
        return word


class Extension:
    def __init__(self, cyc=0):
        self.t = cyc               # edges since reset; 24-bit counter is its low 24 bits
        self.sync_ui_s1 = 0
        self.sync_ui = 0
        self.sync_uio_s1 = 0
        self.sync_uio = 0
        self.data_page = [0] * 4
        self.run_page = [0] * 4
        self.fetch_page = [0] * 4
        self.held = {
            "w": [0] * 4, "r": [0] * 4,
            "W": [0] * 4, "R": [0] * 4,
            "c": [0] * 4, "t": [0] * 4,
            "h": [0] * 4,
        }
        self.buf1 = _SharedBufferState()
        self.buf2 = _SharedBufferState()
        self.watch_ps = 0
        self.watch_src = 0
        self.watch_freeze = 0
        self.watch_lvl_low = 0
        self.watch_armed = False
        self.watch_got_reply = False
        self.watch_timed_out = False
        self.watch_contend = False
        self.pp_en_prev = 0
        self.pp_out_prev = 0
        self.pp_stable_cnt = [0] * 8
        self.watch_mask = 0
        self.watch_base = 0
        self.watch_reload_lo = 0
        self.watch_reload_hi = 0
        self.watch_div = 0
        self.watch_cnt = 0

    # Backwards-compatible aliases for DR 0037 callers inspecting `ext.*`:
    @property
    def writer(self): return self.buf1.writer
    @property
    def reader(self): return self.buf1.reader
    @property
    def wptr(self): return self.buf1.wptr
    @property
    def rptr(self): return self.buf1.rptr
    @property
    def mem(self): return self.buf1.mem
    @property
    def pending(self):
        return (
            self.buf1.pending
            or self.buf2.pending
            or self.buf1.cap_w1_due
            or self.buf2.cap_w1_due
            or self.buf1.cap_mode != 0
            or self.buf2.cap_mode != 0
            or self.watch_armed
        )

    def word(self):
        return self.buf1.word(self.t)

    def word2(self):
        return self.buf2.word(self.t)

    @property
    def watch_cfg_byte(self):
        return ((self.watch_lvl_low << 6) | (self.watch_freeze << 5) | (self.watch_src << 4)
                | (int(self.watch_contend) << 3) | (int(self.watch_timed_out) << 2)
                | (int(self.watch_got_reply) << 1) | int(self.watch_armed))

    def _clock_buf(self, b: _SharedBufferState, prefix: str, ops, running, sync_ui, sync_uio):
        writer, reader = b.writer, b.reader
        old_mask = b.cap_mask
        was_draining = b.cap_drain
        mem_wen = bool(b.pending) and (self.t % 2 == 0)
        if mem_wen:
            b.mem[b.pending[0]] = (b.pending[1], self.t)
            b.pending = None
            b.cap_drain = False
            if b.cap_w1_due:
                b.pending = (b.wnext, b.cap_w1_word)
                b.wnext = (b.wnext + 1) & 0x3FF
                b.cap_w1_due = False
                b.cap_drain = True

        clear_hi = not running[writer]
        cap_cfg_val = next((v & 0xFF for e, k, v in ops if e == 0 and k == prefix + "cap_cfg"), None)
        configuring = any(e == 0 and k == prefix + "cfg" for e, k, v in ops)
        software_write = not was_draining and b.cap_mode == 0 and cap_cfg_val is None
        for eng, kind, v in ops:
            if kind == prefix + "cfg" and eng == 0:
                b.writer, b.reader, clear_hi = v & 3, (v >> 4) & 3, True
                if prefix == "b2_":
                    b.msg_count = 0
            elif kind == prefix + "msg" and prefix == "b2_" and eng == writer and not configuring:
                b.msg_count = (b.msg_count + 1) & 0xFF
            elif kind == prefix + "cap_mask" and eng == 0:
                b.cap_mask = v & 0xFF
            elif software_write and kind in (prefix + "wlo", prefix + "whi", prefix + "hi", prefix + "store"):
                if eng != writer:
                    continue
                if kind == prefix + "wlo":
                    b.wnext, b.moved = (b.wnext & 0x300) | v, True
                elif kind == prefix + "whi":
                    b.wnext, b.moved = (b.wnext & 0xFF) | ((v & 3) << 8), True
                elif kind == prefix + "hi":
                    b.hi = v
                else:
                    if b.last_store is not None and self.t - b.last_store < 2:
                        raise ModelError("two BUF_LO writes less than 2 cycles apart")
                    b.pending, b.moved = (b.wnext, (b.hi << 8) | v), False
                    b.wnext, b.last_store = (b.wnext + 1) & 0x3FF, self.t
            elif eng == reader and kind in (prefix + "rlo", prefix + "rhi", prefix + "next"):
                if kind == prefix + "rlo":
                    b.rptr = (b.rptr & 0x300) | v
                elif kind == prefix + "rhi":
                    b.rptr = (b.rptr & 0xFF) | ((v & 3) << 8)
                else:
                    b.rptr = (b.rptr + 1) & 0x3FF
                b.rptr_edge = self.t

        if cap_cfg_val is not None:
            mode = cap_cfg_val & 3
            b.cap_mode = 0 if mode == 3 else mode
            b.cap_src = (cap_cfg_val >> 2) & 1
            init_pins = sync_ui if b.cap_src else sync_uio
            b.cap_prev = init_pins
            b.cap_seen = init_pins
            if b.cap_mode:
                b.cap_ovf = False
        elif b.cap_mode != 0:
            pins = sync_ui if b.cap_src else sync_uio
            rec_diff = (pins ^ b.cap_prev) & old_mask
            step_diff = (pins ^ b.cap_seen) & old_mask
            b.cap_seen = pins
            b.cap_prev = ((b.cap_prev & old_mask) | (pins & ~old_mask)) & 0xFF
            if b.pending is not None:
                if step_diff != 0:
                    b.cap_ovf = True
            elif rec_diff != 0:
                if step_diff == 0:
                    b.cap_ovf = True
                b.cap_rec_addr = b.wnext
                b.cap_drain = True
                b.cap_prev = pins
                if b.cap_mode == 1:
                    w0 = ((self.t & 0xFF) << 8) | ((self.t >> 8) & 0xFF)
                    b.cap_w1_word = (pins << 8) | rec_diff
                    b.cap_w1_due = True
                else:
                    w0 = (pins << 8) | (self.t & 0xFF)
                b.pending = (b.wnext, w0)
                b.wnext = (b.wnext + 1) & 0x3FF
                b.moved = False

        if clear_hi:
            b.hi = 0

    def clock(self, ops=(), running=(True,) * 4, ui_in=0, uio_in=0, uio_out=0, uio_oe=0, uio_od=0):
        """`ops`: (engine, kind, value) of the instructions that end on this edge."""
        ui_b, uio_b = ui_in & 0xFF, uio_in & 0xFF
        sync_ui_cur, sync_uio_cur = self.sync_ui, self.sync_uio
        self._clock_buf(self.buf1, "", ops, running, sync_ui_cur, sync_uio_cur)
        self._clock_buf(self.buf2, "b2_", ops, running, sync_ui_cur, sync_uio_cur)

        pp_en_now = (uio_oe & ~uio_od) & 0xFF
        uio_out_b = uio_out & 0xFF
        contend_now = False
        for pb in range(8):
            en_now = (pp_en_now >> pb) & 1
            en_prv = (self.pp_en_prev >> pb) & 1
            out_now = (uio_out_b >> pb) & 1
            out_prv = (self.pp_out_prev >> pb) & 1
            in_sync = (sync_uio_cur >> pb) & 1
            if en_now and en_prv and (out_now == out_prv) and self.pp_stable_cnt[pb] >= 5 and (in_sync != out_now):
                contend_now = True

        watch_cfg_w = watch_mask_w = watch_lo_w = watch_hi_w = None
        for eng, kind, v in sorted(ops, key=lambda item: item[0], reverse=True):
            if kind == "watch_cfg":
                watch_cfg_w = v & 0xFF
            elif kind == "watch_mask":
                watch_mask_w = v & 0xFF
            elif kind == "watch_lo":
                watch_lo_w = v & 0xFF
            elif kind == "watch_hi":
                watch_hi_w = v & 0xFF

        for eng, kind, v in ops:
            if kind == "run":
                self.fetch_page[eng] = self.run_page[eng]
            elif kind == "page":
                self.data_page[eng], self.run_page[eng] = v & 3, (v >> 4) & 3
            elif kind == "hold_cyc_all":
                self.held["c"][eng] = (self.t >> 8) & 0xFF
                self.held["t"][eng] = (self.t >> 16) & 0xFF
            elif kind.startswith("hold_"):
                self.held[kind[-1]][eng] = v

        pre_armed = self.watch_armed
        pre_mask = self.watch_mask
        if watch_mask_w is not None:
            self.watch_mask = watch_mask_w
        if watch_lo_w is not None:
            self.watch_reload_lo = watch_lo_w
            if not pre_armed and watch_cfg_w is None:
                self.watch_cnt = (self.watch_cnt & 0xFF00) | watch_lo_w
        if watch_hi_w is not None:
            self.watch_reload_hi = watch_hi_w
            if not pre_armed and watch_cfg_w is None:
                self.watch_cnt = ((watch_hi_w & 0xFF) << 8) | (self.watch_cnt & 0xFF)

        if watch_cfg_w is not None:
            if (watch_cfg_w & 3) == 3:
                self.watch_armed = False
                self.watch_got_reply = False
                self.watch_timed_out = False
                self.watch_contend = False
            else:
                self.watch_ps = watch_cfg_w & 3
                self.watch_src = (watch_cfg_w >> 2) & 1
                self.watch_freeze = (watch_cfg_w >> 4) & 1
                self.watch_lvl_low = (watch_cfg_w >> 5) & 1
                self.watch_base = 0xFF if self.watch_lvl_low else (sync_ui_cur if self.watch_src else sync_uio_cur)
                rhi = watch_hi_w if watch_hi_w is not None else self.watch_reload_hi
                rlo = watch_lo_w if watch_lo_w is not None else self.watch_reload_lo
                reload_v = ((rhi & 0xFF) << 8) | (rlo & 0xFF)
                self.watch_cnt = reload_v
                self.watch_div = 0
                self.watch_armed = reload_v != 0
                self.watch_got_reply = False
                self.watch_timed_out = reload_v == 0
                self.watch_contend = False
        elif pre_armed:
            wpins = sync_ui_cur if self.watch_src else sync_uio_cur
            whit = (((wpins ^ self.watch_base) & pre_mask) != 0)
            if not self.watch_lvl_low:
                self.watch_base = wpins
            if contend_now:
                self.watch_contend = True
            if whit:
                self.watch_got_reply = True
                if self.watch_freeze:
                    self.watch_armed = False
            if not (whit and self.watch_freeze):
                tick = (
                    True if self.watch_ps == 0 else
                    ((self.watch_div & 0xF) == 0xF) if self.watch_ps == 1 else
                    (self.watch_div == 0xFF)
                )
                self.watch_div = (self.watch_div + 1) & 0xFF
                if tick:
                    if self.watch_cnt == 1:
                        self.watch_cnt = 0
                        self.watch_armed = False
                        if not (self.watch_got_reply or whit):
                            self.watch_timed_out = True
                    else:
                        self.watch_cnt = (self.watch_cnt - 1) & 0xFFFF

        for sb in range(8):
            en_now = (pp_en_now >> sb) & 1
            en_prv = (self.pp_en_prev >> sb) & 1
            out_now = (uio_out_b >> sb) & 1
            out_prv = (self.pp_out_prev >> sb) & 1
            if not en_now:
                self.pp_stable_cnt[sb] = 0
            elif (not en_prv) or (out_now != out_prv):
                self.pp_stable_cnt[sb] = 1
            elif self.pp_stable_cnt[sb] != 6:
                self.pp_stable_cnt[sb] += 1
        self.pp_en_prev = pp_en_now
        self.pp_out_prev = uio_out_b

        self.sync_ui = self.sync_ui_s1
        self.sync_ui_s1 = ui_b
        self.sync_uio = self.sync_uio_s1
        self.sync_uio_s1 = uio_b

        for eng in range(4):
            if not running[eng]:
                self.data_page[eng] = self.run_page[eng] = self.fetch_page[eng] = 0
                for h in self.held.values():
                    h[eng] = 0
        self.t += 1


def _w_ext(kind):
    return lambda m, v: [("ext", kind, v)]


def _r_held(which):
    return lambda m: (m.ext.held[which][m.eng_id], [])


def _r_page(m):
    return m.ext.fetch_page[m.eng_id] << 4 | m.ext.data_page[m.eng_id], []


def _r_ptr(attr, which):
    def rd(m):
        v = getattr(m.ext, attr)
        return v & 0xFF, [("ext", "hold_" + which, v >> 8)]
    return rd


def _r_buf2_ptr(attr, which):
    def rd(m):
        v = getattr(m.ext.buf2, attr)
        return v & 0xFF, [("ext", "hold_" + which, v >> 8)]
    return rd


# ---------------------------------------------------------------------------
# DR 0015 P1 and P2, restated from the 2026-10-10 dated note.
#   P1: W = CRC_CFG[4:0] + 1, M = 2^W - 1, all registers 32 bits.
#     normal:    fb = d ^ STATE[W-1]; STATE <- (STATE << 1) ^ (fb ? POLY : 0)
#     reflected: fb = d ^ STATE[0];   STATE <- ((STATE & M) >> 1) ^ (fb ? POLY : 0)
#     CRC_BYTE = eight steps, Rs LSB first if reflected, else MSB first.
#     CRC_STATE reads (STATE & M), CRC_NEXT reads ((STATE ^ inv) & M), each at
#     the byte pointer; POLY / STATE / NEXT accesses advance the pointer, a
#     CRC_CFG write rewinds it.
#   P2: LINE_CFG [1:0] NRZI (01 toggle on 0, 10 toggle on 1, else NRZ),
#     [3:2] stuff rule (01 after N ones -> a 0; 10 after N equal -> the
#     complement of the last bit; else off), [6:4] N, [7] loads the level.
# ---------------------------------------------------------------------------
CRC_BYTE_COST = 9
MASK32 = 0xFFFFFFFF


def crc_step(state, poly, wm1, refl, d):
    width_mask = (1 << (wm1 + 1)) - 1
    if refl:
        fb = (d ^ state) & 1
        new = (state & width_mask) >> 1
    else:
        fb = (d ^ (state >> wm1)) & 1
        new = (state << 1) & MASK32
    return new ^ (poly if fb else 0)


def _byte_at(value, ptr):
    return (value >> (8 * ptr)) & 0xFF


def _r_crc_cfg(m):
    return m.crc_wm1 | (m.crc_refl << 5) | (m.crc_inv << 6), []


def _r_crc(which):
    def rd(m):
        width_mask = (1 << (m.crc_wm1 + 1)) - 1
        if which == "poly":
            v = m.crc_poly
        elif which == "state":
            v = m.crc_state & width_mask
        else:
            v = (m.crc_state ^ (MASK32 if m.crc_inv else 0)) & width_mask
        return _byte_at(v, m.crc_ptr), [("set", "crc_ptr", (m.crc_ptr + 1) & 3)]
    return rd


def _w_crc_cfg(m, v):
    return [("set", "crc_wm1", v & 0x1F), ("set", "crc_refl", v >> 5 & 1),
            ("set", "crc_inv", v >> 6 & 1), ("set", "crc_ptr", 0)]


def _w_crc_byte_reg(attr):
    def wr(m, v):
        shift = 8 * m.crc_ptr
        cur = getattr(m, attr)
        new = (cur & ~(0xFF << shift) & MASK32) | ((v & 0xFF) << shift)
        return [("set", attr, new), ("set", "crc_ptr", (m.crc_ptr + 1) & 3)]
    return wr


def _w_crc_bit(m, v):
    return [("set", "crc_state", crc_step(m.crc_state, m.crc_poly, m.crc_wm1, m.crc_refl, v & 1))]


def _w_crc_byte(m, v):
    order = range(8) if m.crc_refl else range(7, -1, -1)
    s = m.crc_state
    for i in order:
        s = crc_step(s, m.crc_poly, m.crc_wm1, m.crc_refl, v >> i & 1)
    return [("set", "crc_state", s)]


def _w_line_cfg(m, v):
    return [("set", "line_cfg", v & 0x7F), ("set", "line_lvl", v >> 7 & 1),
            ("set", "line_cnt", 0), ("set", "line_stuf", 0)]


def _w_line_put(m, v):
    mode, rule, n = m.line_cfg & 3, m.line_cfg >> 2 & 3, m.line_cfg >> 4 & 7
    due = rule in (1, 2) and m.line_cnt == n
    if due:
        e = 0 if rule == 1 else 1 - m.line_prev
    else:
        e = v & 1
    if rule == 1:
        cnt = m.line_cnt + 1 if e else 0
    else:
        cnt = m.line_cnt + 1 if e == m.line_prev else 1
    if mode == 1:
        lvl = m.line_lvl if e else 1 - m.line_lvl
    elif mode == 2:
        lvl = 1 - m.line_lvl if e else m.line_lvl
    else:
        lvl = e
    return [("set", "line_lvl", lvl), ("set", "line_prev", e),
            ("set", "line_cnt", cnt & 7), ("set", "line_stuf", int(due))]


CONTROL = {c.k: c for c in (
    Ctl(0x00, "UIO_DIR", True, True, 1, 1, _r_attr("uio_dir"), _w_attr("dir")),
    Ctl(0x01, "UIO_OD", True, True, 1, 1, _r_attr("uio_od"), _w_attr("od")),
    Ctl(0x02, "PM_ADDR", True, True, 1, 1, _r_attr("pm_addr"), _w_attr("pm_addr")),
    Ctl(0x03, "PM_DATA_HI", True, True, 2, 1, _r_pm_hi, _w_attr("pm_hi")),
    Ctl(0x04, "PM_DATA_LO", True, True, 1, 2, _r_pm_lo, _w_pm_lo),
    Ctl(0x05, "RUN", False, True, 1, 2, None, _w_run),
    Ctl(0x06, "PM_CRC_LO", True, True, 1, 1, lambda m: (m.crc & 0xFF, []),
        lambda m, v: [("crc_clear",)]),
    Ctl(0x07, "PM_CRC_HI", True, True, 1, 1, lambda m: (m.crc >> 8, []),
        lambda m, v: [("crc_clear",)]),
    Ctl(0x08, "BOOT_STATUS", True, False, 1, 1, lambda m: (BOOT_STATUS_SERIAL, []), None),
    Ctl(0x09, "HW_ID", True, False, 1, 1, lambda m: (HW_ID_VALUE, []), None),
    # DR 0015 P1 (2026-10-10 note): CRC / LFSR step.
    Ctl(0x10, "CRC_CFG", True, True, 1, 1, _r_crc_cfg, _w_crc_cfg),
    Ctl(0x11, "CRC_POLY", True, True, 1, 1, _r_crc("poly"), _w_crc_byte_reg("crc_poly")),
    Ctl(0x12, "CRC_STATE", True, True, 1, 1, _r_crc("state"), _w_crc_byte_reg("crc_state")),
    Ctl(0x13, "CRC_BIT", False, True, 1, 1, None, _w_crc_bit),
    Ctl(0x14, "CRC_BYTE", False, True, 1, CRC_BYTE_COST, None, _w_crc_byte),
    Ctl(0x15, "CRC_NEXT", True, False, 1, 1, _r_crc("next"), None),
    # DR 0015 P2: NRZI + bit stuffing.
    Ctl(0x16, "LINE_CFG", True, True, 1, 1, lambda m: (m.line_cfg, []), _w_line_cfg),
    Ctl(0x17, "LINE_PUT", False, True, 1, 1, None, _w_line_put),
    Ctl(0x18, "LINE_OUT", True, False, 1, 1,
        lambda m: (((1 - m.line_lvl) << 1) | m.line_lvl, []), None),
    Ctl(0x19, "LINE_STUF", True, False, 1, 1, lambda m: (m.line_stuf, []), None),
    # DR 0027: 4-engine concurrent control space (all 1-cycle WCTL and 1-cycle RCTL).
    Ctl(0x1A, "ENG_CTRL", True, True, 1, 1,
        lambda m: (((m.cfg_target_eng & 3) << 6) | ((m.eng_id & 3) << 4) | (m.eng_run_mask & 0xF), []),
        lambda m, v: [("eng_ctrl", v & 0xFF)]),
    Ctl(0x1B, "PIN_UO_MASK", True, True, 1, 1,
        lambda m: (m.uo_masks[m.eng_id], []),
        lambda m, v: [("pin_uo_mask", v & 0xFF)]),
    Ctl(0x1C, "PIN_UIO_MASK", True, True, 1, 1,
        lambda m: (m.uio_masks[m.eng_id], []),
        lambda m, v: [("pin_uio_mask", v & 0xFF)]),
    Ctl(0x1D, "MBOX_DATA", True, True, 1, 1,
        lambda m: (m.mbox_data[m.eng_id], [("mbox_pop",)]),
        lambda m, v: [("mbox_send", v & 0xFF)]),
    Ctl(0x1E, "MBOX_STATUS", True, True, 1, 1,
        lambda m: ((((m.mbox_valid >> m.eng_id) & 1) << 7)
                   | ((m.mbox_dest[m.eng_id] & 3) << 4)
                   | (m.mbox_valid & 0xF), []),
        lambda m, v: [("mbox_status", v & 0xFF)]),
    Ctl(0x1F, "SEC_PM_LO", True, True, 1, 1,
        lambda m: ((m.crc if m.cfg_target_eng == 0 else m.sec_crc[m.cfg_target_eng]) & 0xFF, []),
        lambda m, v: [("sec_pm_lo", v & 0xFF)]),
    # DR 0037: pages, shared buffer, cycle counter (all 1 cycle).
    Ctl(0x20, "PM_PAGE", True, True, 1, 1, _r_page, _w_ext("page")),
    Ctl(0x21, "BUF_CFG", True, True, 1, 1,
        lambda m: (m.ext.reader << 4 | m.ext.writer, []), _w_ext("cfg")),
    Ctl(0x22, "BUF_WLO", True, True, 1, 1, _r_ptr("wptr", "w"), _w_ext("wlo")),
    Ctl(0x23, "BUF_WHI", True, True, 1, 1, _r_held("w"), _w_ext("whi")),
    Ctl(0x24, "BUF_RLO", True, True, 1, 1, _r_ptr("rptr", "r"), _w_ext("rlo")),
    Ctl(0x25, "BUF_RHI", True, True, 1, 1, _r_held("r"), _w_ext("rhi")),
    Ctl(0x26, "BUF_HI", True, True, 1, 1, lambda m: (m.ext.word() >> 8, []), _w_ext("hi")),
    Ctl(0x27, "BUF_LO", True, True, 1, 1,
        lambda m: (m.ext.word() & 0xFF, [("ext", "next", 0)]), _w_ext("store")),
    Ctl(0x28, "CYC_LO", True, False, 1, 1,
        lambda m: (m.ext.t & 0xFF, [("ext", "hold_cyc_all", 0)]), None),
    Ctl(0x29, "CYC_HI", True, False, 1, 1, _r_held("c"), None),
    # DR 0039: pin-change capture, watch timer, and second shared buffer (all 1 cycle).
    Ctl(0x2A, "CAP_CFG", True, True, 1, 1,
        lambda m: (m.ext.buf1.cap_cfg_byte, []), _w_ext("cap_cfg")),
    Ctl(0x2B, "CAP_MASK", True, True, 1, 1,
        lambda m: (m.ext.buf1.cap_mask, []), _w_ext("cap_mask")),
    Ctl(0x2C, "WATCH_CFG", True, True, 1, 1,
        lambda m: (m.ext.watch_cfg_byte, []), _w_ext("watch_cfg")),
    Ctl(0x2D, "WATCH_MASK", True, True, 1, 1,
        lambda m: (m.ext.watch_mask, []), _w_ext("watch_mask")),
    Ctl(0x2E, "WATCH_LO", True, True, 1, 1,
        lambda m: (m.ext.watch_cnt & 0xFF, [("ext", "hold_h", (m.ext.watch_cnt >> 8) & 0xFF)]),
        _w_ext("watch_lo")),
    Ctl(0x2F, "WATCH_HI", True, True, 1, 1, _r_held("h"), _w_ext("watch_hi")),
    Ctl(0x31, "BUF2_CFG", True, True, 1, 1,
        lambda m: ((m.ext.buf2.reader << 4) | m.ext.buf2.writer, []), _w_ext("b2_cfg")),
    Ctl(0x32, "BUF2_WLO", True, True, 1, 1, _r_buf2_ptr("wptr", "W"), _w_ext("b2_wlo")),
    Ctl(0x33, "BUF2_WHI", True, True, 1, 1, _r_held("W"), _w_ext("b2_whi")),
    Ctl(0x34, "BUF2_RLO", True, True, 1, 1, _r_buf2_ptr("rptr", "R"), _w_ext("b2_rlo")),
    Ctl(0x35, "BUF2_RHI", True, True, 1, 1, _r_held("R"), _w_ext("b2_rhi")),
    Ctl(0x36, "BUF2_HI", True, True, 1, 1, lambda m: (m.ext.word2() >> 8, []), _w_ext("b2_hi")),
    Ctl(0x37, "BUF2_LO", True, True, 1, 1,
        lambda m: (m.ext.word2() & 0xFF, [("ext", "b2_next", 0)]), _w_ext("b2_store")),
    Ctl(0x38, "CYC_TOP", True, False, 1, 1, _r_held("t"), None),
    Ctl(0x39, "MSG_COUNT", True, True, 1, 1,
        lambda m: (m.ext.buf2.msg_count, []), _w_ext("b2_msg")),
    Ctl(0x3A, "CAP2_CFG", True, True, 1, 1,
        lambda m: (m.ext.buf2.cap_cfg_byte, []), _w_ext("b2_cap_cfg")),
    Ctl(0x3B, "CAP2_MASK", True, True, 1, 1,
        lambda m: (m.ext.buf2.cap_mask, []), _w_ext("b2_cap_mask")),
)}
# Every k not in CONTROL is unassigned: write = 1-cycle no-op, read = 0x00 in 1 cycle.


def _wctl(m, i):
    k = i.imm
    c = CONTROL.get(k)
    if c is None or not c.writable:
        return 1, [], {"ctl": k, "dir": "w", "noop": True,
                       "kind": "unassigned" if c is None else "read-only"}
    return c.wcost, c.write(m, m.regs[i.rd]), {"ctl": k, "dir": "w", "name": c.name}


def _rctl(m, i):
    k = i.imm
    c = CONTROL.get(k)
    if c is None or not c.readable:
        # unassigned, or write-only RUN: 0x00 in 1 cycle
        return 1, [("reg", i.rd, 0)], {"ctl": k, "dir": "r", "noop": True,
                                       "kind": "unassigned" if c is None else "write-only"}
    val, side = c.read(m)
    return c.rcost, [("reg", i.rd, val)] + side, {"ctl": k, "dir": "r", "name": c.name}


# ---------------------------------------------------------------------------
# DR 0012 "Pin mode, per uio[n]", restated bit by bit.
# ---------------------------------------------------------------------------
def pin_mode_oe(uio_out: int, uio_dir: int, uio_od: int) -> int:
    oe = 0
    for n in range(8):
        out_n, dir_n, od_n = (uio_out >> n) & 1, (uio_dir >> n) & 1, (uio_od >> n) & 1
        if od_n:
            bit = 0 if out_n else 1  # open drain: drive low on 0, release on 1
        elif dir_n:
            bit = 1                  # push-pull
        else:
            bit = 0                  # input
        oe |= bit << n
    return oe


# ---------------------------------------------------------------------------
# Encoding helpers (from the DR 0001 field diagram).
# ---------------------------------------------------------------------------
def encode(mnemonic: str, rd: int = 0, rs: int = 0, port: int = 0, imm: int = 0) -> int:
    """Pack fields.  For IN, `rd` is the destination and `port` the port; for
    OUT, `rd` is the SOURCE register (it rides [11:10]) and `port` the port;
    for SHF, `rs` is the direction (0 right, 1 left)."""
    op = BY_MNEMONIC[mnemonic].code
    return (op << 12) | ((rd & 3) << 10) | (((rs | port) & 3) << 8) | (imm & 0xFF)


def wctl(k: int, src: int) -> int:
    return encode("OUT", rd=src, port=PORT_UI_IN, imm=k)


def rctl(rd: int, k: int) -> int:
    return encode("IN", rd=rd, port=PORT_UO_OUT, imm=k)


def disasm(word: int) -> str:
    i = decode(word)
    mn = BY_CODE[i.op].mnemonic
    if mn in ("NOP", "HALT"):
        return mn
    if mn == "LDI":
        return f"LDI R{i.rd}, {i.imm:#04x}"
    if mn in ("MOV", "ADD", "SUB", "AND", "OR", "XOR"):
        return f"{mn} R{i.rd}, R{i.rs}"
    if mn == "SHF":
        return f"SHF R{i.rd}, {'LEFT' if i.rs & 1 else 'RIGHT'}"
    if mn == "IN":
        if i.rs == PORT_UO_OUT:
            c = CONTROL.get(i.imm)
            return f"RCTL R{i.rd}, {c.name if c else hex(i.imm)}"
        return f"IN R{i.rd}, port{i.rs:02b}"
    if mn == "OUT":
        if i.rs == PORT_UI_IN:
            c = CONTROL.get(i.imm)
            return f"WCTL {c.name if c else hex(i.imm)}, R{i.rd}"
        return f"OUT port{i.rs:02b}, R{i.rd}"
    return f"{mn} {i.imm}"


# ---------------------------------------------------------------------------
# The machine.
# ---------------------------------------------------------------------------
Row = namedtuple("Row", "pc regs z c halted uo_out uio_out uio_oe")
ROW_FIELDS = Row._fields

Event = namedtuple("Event", "edge pc word mnemonic cost info")


class Machine:
    """State after a serial load of `image` (list of 16-bit words, address 0
    upward).  `Machine(image)` is row 0; each `step()` is one clock edge.
    `cyc` is DR 0037's cycle counter at row 0: it has been counting since
    reset, so it depends on how long the load took."""

    def __init__(self, image, cyc=0):
        if not 0 < len(image) <= WORDS:
            raise ModelError(f"image must be 1..{WORDS} words")
        self.pm = {a: w & 0xFFFF for a, w in enumerate(image)}  # known words only
        self.regs = [0] * NREGS
        self.z = 0
        self.c = 0
        self.c_src = None   # which instruction class last wrote C (open-detail labelling)
        self.c_src_log = [None]  # c_src after each edge, indexed like the trace rows
        self.pc = 0
        self.halted = False
        self.uo = 0
        self.uio = 0
        self.uio_dir = 0
        self.uio_od = 0
        self.pm_addr = 0
        self.pm_hi = 0
        self.pm_lo = 0
        self.crc = crc16_words(image)  # DR 0012: CRC covers every committed word, load included
        # DR 0015 P1 / P2: every register clears at reset.
        self.crc_wm1 = self.crc_refl = self.crc_inv = self.crc_ptr = 0
        self.crc_poly = self.crc_state = 0
        self.line_cfg = self.line_lvl = self.line_prev = self.line_cnt = self.line_stuf = 0
        self.ext = Extension(cyc)
        self._ext_ops = []
        # DR 0027 multi-engine control state (Engine 0 default at reset).
        self.eng_id = 0
        self.eng_run_mask = 0x1
        self.cfg_target_eng = 0
        self.uo_masks = [0xFF, 0x00, 0x00, 0x00]
        self.uio_masks = [0xFF, 0x00, 0x00, 0x00]
        self.mbox_data = [0x00, 0x00, 0x00, 0x00]
        self.mbox_valid = 0x0
        self.mbox_dest = [1, 2, 3, 0]
        self.sec_crc = [0, 0, 0, 0]
        self.sec_pm = [{}, {}, {}, {}]
        self.primed = False
        self.edge = 0
        self._remaining = 0
        self._pending = None
        self.events = []

    # -- program memory -----------------------------------------------------
    @property
    def pm_full_addr(self):
        return self.ext.data_page[self.eng_id] << 8 | self.pm_addr

    def pm_read(self, addr):
        if addr not in self.pm:
            raise ModelError(f"read of program-memory word {addr:#05x} that was never loaded or written")
        return self.pm[addr]

    # -- state ----------------------------------------------------------------
    @property
    def uo_mask(self) -> int:
        return self.uo_masks[self.eng_id]

    @property
    def uio_mask(self) -> int:
        return self.uio_masks[self.eng_id]

    @property
    def row(self) -> Row:
        return Row(self.pc, tuple(self.regs), self.z, self.c, int(self.halted),
                   self.uo & self.uo_masks[self.eng_id],
                   self.uio,
                   pin_mode_oe(self.uio, self.uio_dir, self.uio_od) & self.uio_masks[self.eng_id])

    def _apply(self, writes):
        for w in writes:
            kind = w[0]
            if kind == "reg":
                self.regs[w[1]] = w[2] & 0xFF
            elif kind == "pc":
                self.pc = w[1] & 0xFF
            elif kind == "z":
                self.z = w[1]
            elif kind == "c":
                self.c, self.c_src = w[1], w[2]
            elif kind == "uo":
                self.uo = w[1]
            elif kind == "uio":
                self.uio = w[1]
            elif kind == "dir":
                self.uio_dir = w[1]
            elif kind == "od":
                self.uio_od = w[1]
            elif kind == "pm_addr":
                self.pm_addr = w[1] & 0xFF
            elif kind == "pm_hi":
                self.pm_hi = w[1]
            elif kind == "pm_lo":
                self.pm_lo = w[1]
            elif kind == "pm":
                self.pm[w[1]] = w[2]
                self.crc = crc16_update_word(self.crc, w[2])
            elif kind == "crc_clear":
                self.crc = 0
            elif kind == "halt":
                self.halted = True
            elif kind == "set":
                setattr(self, w[1], w[2])
            elif kind == "eng_ctrl":
                if self.eng_id == 0:
                    v = w[1] & 0xFF
                    self.cfg_target_eng = (v >> 4) & 0x3
                    if not (v & 0x80):
                        self.eng_run_mask = (v & 0x0E) | 0x01
            elif kind == "pin_uo_mask":
                if self.eng_id == 0:
                    v = w[1] & 0xFF
                    t = self.cfg_target_eng
                    for k in range(4):
                        self.uo_masks[k] = v if k == t else (self.uo_masks[k] & ~v)
            elif kind == "pin_uio_mask":
                if self.eng_id == 0:
                    v = w[1] & 0xFF
                    t = self.cfg_target_eng
                    for k in range(4):
                        self.uio_masks[k] = v if k == t else (self.uio_masks[k] & ~v)
            elif kind == "mbox_send":
                d = self.mbox_dest[self.eng_id] & 0x3
                self.mbox_data[d] = w[1] & 0xFF
                self.mbox_valid |= 1 << d
            elif kind == "mbox_pop":
                self.mbox_valid &= ~(1 << self.eng_id)
            elif kind == "mbox_status":
                v = w[1] & 0xFF
                self.mbox_dest[self.eng_id] = v & 0x3
                if v & 0x80:
                    self.mbox_valid &= ~(1 << self.eng_id)
            elif kind == "sec_pm_lo":
                if self.eng_id == 0:
                    t = self.cfg_target_eng
                    if t != 0 and not ((self.eng_run_mask >> t) & 1):
                        word = ((self.pm_hi & 0xFF) << 8) | (w[1] & 0xFF)
                        self.sec_pm[t][self.pm_full_addr] = word
                        self.sec_crc[t] = crc16_update_word(self.sec_crc[t], word)
            elif kind == "ext":
                self._ext_ops.append((self.eng_id, w[1], w[2]))
            else:
                raise ModelError(f"unknown write {w!r}")

    def step(self, ui_in: int = 0, uio_in: int = 0) -> Row:
        """One clock edge; `ui_in` / `uio_in` are the pin values on that edge."""
        pre_uio_out = self.uio & ~self.uio_od & 0xFF
        pre_uio_oe = pin_mode_oe(self.uio, self.uio_dir, self.uio_od) & self.uio_masks[self.eng_id]
        pre_uio_od = self.uio_od & self.uio_masks[self.eng_id]
        row = self._step(ui_in, uio_in)
        self.ext.clock(
            self._ext_ops,
            ui_in=ui_in,
            uio_in=uio_in,
            uio_out=pre_uio_out,
            uio_oe=pre_uio_oe,
            uio_od=pre_uio_od,
        )
        self._ext_ops = []
        self.c_src_log.append(self.c_src)
        return row

    def _step(self, ui_in, uio_in) -> Row:
        self.edge += 1
        if not self.primed:
            self.primed = True      # run-phase entry: prime the fetch, execute nothing
            return self.row
        if self.halted:
            return self.row
        if self._remaining:
            self._remaining -= 1
            if self._remaining == 0:
                self._apply(self._pending)
                self._pending = None
            return self.row
        word = self.pm_read(self.ext.fetch_page[self.eng_id] << 8 | self.pc)
        ins = decode(word)
        op = BY_CODE[ins.op]
        cost, writes, info = op.effect(self, ins, ui_in & 0xFF, uio_in & 0xFF)
        if not any(w[0] in ("pc", "halt") for w in writes):
            writes = writes + [("pc", (self.pc + 1) & 0xFF)]
        elif any(w[0] == "halt" for w in writes):
            writes = writes + [("pc", self.pc)]  # HALT: PC holds
        self.events.append(Event(self.edge, self.pc, word, op.mnemonic, cost, info))
        if cost == 1:
            self._apply(writes)
        else:
            self._remaining = cost - 1
            self._pending = writes
        return self.row


def static_cost(word: int) -> int:
    """Cycle cost of one instruction word, from the tables alone (no state):
    DR 0001's 1 / imm8+1 and DR 0012's per-index control costs."""
    i = decode(word)
    mn = BY_CODE[i.op].mnemonic
    if mn == "WAIT":
        return i.imm + 1
    if mn == "OUT" and i.rs == PORT_UI_IN:
        c = CONTROL.get(i.imm)
        return c.wcost if c and c.writable else 1
    if mn == "IN" and i.rs == PORT_UO_OUT:
        c = CONTROL.get(i.imm)
        return c.rcost if c and c.readable else 1
    return 1


def run(image, inputs, max_edges: int, idle_after_halt: int = 0, cyc: int = 0):
    """Run `image` until HALT (plus `idle_after_halt` hold edges).

    `inputs(edge) -> (ui_in, uio_in)` gives the pin values on that edge.
    Returns (rows, machine) with rows[e] = state after edge e (rows[0] is
    the reset state).  Raises ModelError if HALT is not reached within
    `max_edges` edges (a non-terminating program is a generator bug)."""
    m = Machine(image, cyc)
    rows = [m.row]
    halted_at = None
    while True:
        if m.edge >= max_edges:
            raise ModelError(f"no HALT within {max_edges} edges (pc={m.pc:#04x})")
        rows.append(m.step(*inputs(m.edge + 1)))
        if m.halted and halted_at is None:
            halted_at = m.edge
        if halted_at is not None and m.edge >= halted_at + idle_after_halt:
            return rows, m


# ---------------------------------------------------------------------------
# DR 0027 4-Engine Concurrent Reference Model (`MultiEngineEmulator`).
# ---------------------------------------------------------------------------
MultiRow = namedtuple(
    "MultiRow",
    "edge uo_out uio_out uio_oe eng_run_mask cfg_target_eng "
    "uo_masks uio_masks mbox_data mbox_valid mbox_dest pcs",
)


class _EngineCoreState:
    """Per-engine datapath state inside `MultiEngineEmulator`."""

    def __init__(self, eng_id: int, words=None):
        self.eng_id = eng_id
        self.pm = {}
        self.crc = 0
        self.serial_loaded = False
        self.sec_sw_loaded = False
        if words:
            if len(words) > WORDS:
                raise ModelError(f"engine {eng_id}: image exceeds {WORDS} words")
            self.pm = {a: w & 0xFFFF for a, w in enumerate(words)}
            self.crc = crc16_words(words)
            self.serial_loaded = True
        self.reset_core()

    @property
    def pm_loaded(self) -> bool:
        return self.serial_loaded or self.sec_sw_loaded

    def reset_core(self):
        self.regs = [0] * NREGS
        self.z = 0
        self.c = 0
        self.c_src = None
        self.pc = 0
        self.halted = False
        self.uo = 0
        self.uio = 0
        self.uio_dir = 0
        self.uio_od = 0
        self.pm_addr = 0
        self.pm_hi = 0
        self.pm_lo = 0
        self.crc_wm1 = self.crc_refl = self.crc_inv = self.crc_ptr = 0
        self.crc_poly = self.crc_state = 0
        self.line_cfg = self.line_lvl = self.line_prev = self.line_cnt = self.line_stuf = 0
        self.primed = False
        self._remaining = 0
        self._pending = None

    @property
    def pm_full_addr(self) -> int:
        return self.ext.data_page[self.eng_id] << 8 | self.pm_addr

    def pm_read(self, addr: int) -> int:
        if addr not in self.pm:
            raise ModelError(
                f"engine {self.eng_id}: read of unwritten program-memory word {addr:#05x}"
            )
        return self.pm[addr]


class MultiEngineEmulator:
    """Cycle-accurate golden reference model of the DR 0027 4-engine top.

    Models four concurrent `protocol_core` engines (`0..3`), hardware-enforced
    disjoint `PIN_UO_MASK` / `PIN_UIO_MASK` steal-and-clear crossbar, DR 0020
    glitch-free open-drain pad muxing, single-cycle 4-inbox `MBOX_DATA` /
    `MBOX_STATUS` (incoming write wins over simultaneous pop/clear; writer
    tie-break `0 > 1 > 2 > 3`), `ENG_CTRL` supervisor gating, and runtime
    `SEC_PM_LO` secondary-SRAM loading.
    """

    NUM_ENGINES = 4

    def __init__(self, images=None, cyc=0):
        if images is None:
            norm = {0: [encode("HALT")]}
        elif isinstance(images, dict):
            norm = dict(images)
        else:
            norm = {i: w for i, w in enumerate(images) if w}
        if not norm.get(0):
            raise ModelError("Engine 0 requires a non-empty initial image")
        for k in norm:
            if not 0 <= k < self.NUM_ENGINES:
                raise ModelError(f"engine index {k!r} out of range 0..3")
        self.engines = [
            _EngineCoreState(i, norm.get(i)) for i in range(self.NUM_ENGINES)
        ]
        self.ext = Extension(cyc)   # DR 0037, `cyc` as in `Machine`
        for e in self.engines:
            e.ext = self.ext
        self.edge = 0
        self.eng_run_mask = 0x1
        self.cfg_target_eng = 0
        self.uo_masks = [0xFF, 0x00, 0x00, 0x00]
        self.uio_masks = [0xFF, 0x00, 0x00, 0x00]
        self.mbox_data = [0x00, 0x00, 0x00, 0x00]
        self.mbox_valid = 0x0
        self.mbox_dest = [1, 2, 3, 0]

    def _engine_active(self, i: int) -> bool:
        if i == 0:
            return True
        return bool((self.eng_run_mask >> i) & 1) and self.engines[i].pm_loaded

    def _sync_shared_view(self, e: _EngineCoreState):
        e.eng_run_mask = self.eng_run_mask
        e.cfg_target_eng = self.cfg_target_eng
        e.uo_masks = list(self.uo_masks)
        e.uio_masks = list(self.uio_masks)
        e.mbox_data = list(self.mbox_data)
        e.mbox_valid = self.mbox_valid
        e.mbox_dest = list(self.mbox_dest)
        e.sec_crc = [eng.crc for eng in self.engines]

    @property
    def row(self) -> MultiRow:
        uo_out = 0
        core_uio = 0
        uio_dir = 0
        uio_od = 0
        for i, e in enumerate(self.engines):
            uo_out |= (e.uo & self.uo_masks[i])
            core_uio |= (e.uio & self.uio_masks[i])
            uio_dir |= (e.uio_dir & self.uio_masks[i])
            uio_od |= (e.uio_od & self.uio_masks[i])
        pad_uio_out = core_uio & ~uio_od & 0xFF
        pad_uio_oe = ((uio_od & ~core_uio) | (~uio_od & uio_dir)) & 0xFF
        return MultiRow(
            edge=self.edge,
            uo_out=uo_out & 0xFF,
            uio_out=pad_uio_out,
            uio_oe=pad_uio_oe,
            eng_run_mask=self.eng_run_mask,
            cfg_target_eng=self.cfg_target_eng,
            uo_masks=tuple(self.uo_masks),
            uio_masks=tuple(self.uio_masks),
            mbox_data=tuple(self.mbox_data),
            mbox_valid=self.mbox_valid,
            mbox_dest=tuple(self.mbox_dest),
            pcs=tuple(e.pc for e in self.engines),
        )

    def assert_disjoint_masks(self):
        for i in range(self.NUM_ENGINES):
            for j in range(i + 1, self.NUM_ENGINES):
                if self.uo_masks[i] & self.uo_masks[j]:
                    raise AssertionError(
                        f"non-disjoint uo_masks[{i}]={self.uo_masks[i]:#04x}, "
                        f"uo_masks[{j}]={self.uo_masks[j]:#04x}"
                    )
                if self.uio_masks[i] & self.uio_masks[j]:
                    raise AssertionError(
                        f"non-disjoint uio_masks[{i}]={self.uio_masks[i]:#04x}, "
                        f"uio_masks[{j}]={self.uio_masks[j]:#04x}"
                    )

    def step(self, ui_in: int = 0, uio_in: int = 0) -> MultiRow:
        self.edge += 1
        ui_b, uio_b = ui_in & 0xFF, uio_in & 0xFF

        # Hold disabled or unloaded secondary engines in reset.
        active = [self._engine_active(i) for i in range(self.NUM_ENGINES)]
        for i in range(1, self.NUM_ENGINES):
            if not active[i]:
                self.engines[i].reset_core()

        # Snapshot pre-edge shared state for simultaneous evaluation.
        pre_dest = list(self.mbox_dest)
        pre_target = self.cfg_target_eng
        pre_run_mask = self.eng_run_mask
        pre_row = self.row
        pre_uio_od = 0
        for idx_e, eng_e in enumerate(self.engines):
            pre_uio_od |= (eng_e.uio_od & self.uio_masks[idx_e])

        shared_ops = []  # (eng_id, write_tuple, pre_pm_addr incl. page, pre_pm_hi)

        for i, e in enumerate(self.engines):
            if not active[i]:
                continue
            if not e.primed:
                e.primed = True
                continue
            if e.halted:
                continue
            if e._remaining:
                e._remaining -= 1
                if e._remaining == 0:
                    self._apply_core_writes(e, e._pending, shared_ops)
                    e._pending = None
                continue

            self._sync_shared_view(e)
            word = e.pm_read(self.ext.fetch_page[i] << 8 | e.pc)
            ins = decode(word)
            op = BY_CODE[ins.op]
            cost, writes, _info = op.effect(e, ins, ui_b, uio_b)
            if not any(w[0] in ("pc", "halt") for w in writes):
                writes = writes + [("pc", (e.pc + 1) & 0xFF)]
            elif any(w[0] == "halt" for w in writes):
                writes = writes + [("pc", e.pc)]
            if cost == 1:
                self._apply_core_writes(e, writes, shared_ops)
            else:
                e._remaining = cost - 1
                e._pending = writes

        # Apply shared DR 0027 register updates atomically on this edge.
        mbox_sends = {}   # writer_id -> byte
        mbox_clears = set()
        new_dest = list(self.mbox_dest)

        for eng_id, w, pre_pm_addr, pre_pm_hi in shared_ops:
            kind = w[0]
            if kind == "eng_ctrl" and eng_id == 0:
                v = w[1] & 0xFF
                self.cfg_target_eng = (v >> 4) & 0x3
                if not (v & 0x80):
                    self.eng_run_mask = (v & 0x0E) | 0x01
            elif kind == "pin_uo_mask" and eng_id == 0:
                v = w[1] & 0xFF
                for k in range(self.NUM_ENGINES):
                    self.uo_masks[k] = v if k == pre_target else (self.uo_masks[k] & ~v)
            elif kind == "pin_uio_mask" and eng_id == 0:
                v = w[1] & 0xFF
                for k in range(self.NUM_ENGINES):
                    self.uio_masks[k] = v if k == pre_target else (self.uio_masks[k] & ~v)
            elif kind == "sec_pm_lo" and eng_id == 0:
                if pre_target != 0 and not ((pre_run_mask >> pre_target) & 1):
                    word = ((pre_pm_hi & 0xFF) << 8) | (w[1] & 0xFF)
                    tgt = self.engines[pre_target]
                    tgt.pm[pre_pm_addr] = word
                    tgt.crc = crc16_update_word(tgt.crc, word)
                    tgt.sec_sw_loaded = True
            elif kind == "mbox_send":
                mbox_sends[eng_id] = w[1] & 0xFF
            elif kind == "mbox_pop":
                mbox_clears.add(eng_id)
            elif kind == "mbox_status":
                v = w[1] & 0xFF
                new_dest[eng_id] = v & 0x3
                if v & 0x80:
                    mbox_clears.add(eng_id)

        self.mbox_dest = new_dest
        self.ext.clock(
            [(i, w[1], w[2]) for i, w, _, _ in shared_ops if w[0] == "ext"],
            active,
            ui_in=ui_b,
            uio_in=uio_b,
            uio_out=pre_row.uio_out,
            uio_oe=pre_row.uio_oe,
            uio_od=pre_uio_od & 0xFF,
        )

        # Resolve per-inbox updates (incoming write wins over simultaneous pop/clear;
        # deterministic writer priority 0 > 1 > 2 > 3).
        for inbox in range(self.NUM_ENGINES):
            writers = [w for w in range(self.NUM_ENGINES)
                       if w in mbox_sends and pre_dest[w] == inbox]
            if writers:
                winner = writers[0]
                self.mbox_data[inbox] = mbox_sends[winner]
                self.mbox_valid |= 1 << inbox
            elif inbox in mbox_clears:
                self.mbox_valid &= ~(1 << inbox)

        # If a secondary engine was disabled on this edge, reset its core state immediately
        # so its outputs drop to 0 on the same edge as in RTL (`eng_rst_n = rst_n && eng_enabled`).
        for j in range(1, self.NUM_ENGINES):
            if not self._engine_active(j):
                self.engines[j].reset_core()

        self.assert_disjoint_masks()
        return self.row

    @staticmethod
    def _apply_core_writes(e: _EngineCoreState, writes, shared_ops: list):
        pre_pm_addr = e.pm_full_addr
        pre_pm_hi = e.pm_hi
        for w in writes:
            kind = w[0]
            if kind == "reg":
                e.regs[w[1]] = w[2] & 0xFF
            elif kind == "pc":
                e.pc = w[1] & 0xFF
            elif kind == "z":
                e.z = w[1]
            elif kind == "c":
                e.c, e.c_src = w[1], w[2]
            elif kind == "uo":
                e.uo = w[1] & 0xFF
            elif kind == "uio":
                e.uio = w[1] & 0xFF
            elif kind == "dir":
                e.uio_dir = w[1] & 0xFF
            elif kind == "od":
                e.uio_od = w[1] & 0xFF
            elif kind == "pm_addr":
                e.pm_addr = w[1] & 0xFF
            elif kind == "pm_hi":
                e.pm_hi = w[1] & 0xFF
            elif kind == "pm_lo":
                e.pm_lo = w[1] & 0xFF
            elif kind == "pm":
                e.pm[w[1]] = w[2] & 0xFFFF
                e.crc = crc16_update_word(e.crc, w[2] & 0xFFFF)
            elif kind == "crc_clear":
                e.crc = 0
            elif kind == "halt":
                e.halted = True
            elif kind == "set":
                setattr(e, w[1], w[2])
            elif kind in ("eng_ctrl", "pin_uo_mask", "pin_uio_mask",
                          "mbox_send", "mbox_pop", "mbox_status", "sec_pm_lo", "ext"):
                shared_ops.append((e.eng_id, w, pre_pm_addr, pre_pm_hi))
            else:
                raise ModelError(f"unknown write {w!r}")
