"""DALI controller side: commands sent to control gear, and grading of its replies.

Adds IEC 62386-101 / 62386-102 commands and backward-frame timing to the bus
levels and Manchester tolerances of `reference_models/dali.py`, which stays
byte-identical because earlier records hash it. Times are core cycles at the
proposed 50 MHz.
"""
from math import ceil, floor

from reference_models.dali import TE, TE_MAX, TE_MIN, cells, forward_run

STOP_HALF_BITS = 4
BACKWARD_DELAY_MIN_TE = 7
BACKWARD_DELAY_MAX_TE = 22
BACKWARD_DELAY_MIN_CYCLES = ceil(BACKWARD_DELAY_MIN_TE * TE)
BACKWARD_DELAY_MAX_CYCLES = floor(BACKWARD_DELAY_MAX_TE * TE)
QUERY_ACTUAL_LEVEL_OPCODE = 0xA0
DIRECT_ARC_MASK = 0xFF


def encode_direct_arc(short_addr, level):
    """16-bit forward word for Direct Arc Power Control (`0AAA AAAS`, S = 0)."""
    if not (0 <= short_addr < 64):
        raise ValueError(f"short address {short_addr} out of range 0..63")
    if not (0 <= level <= 0xFF):
        raise ValueError(f"arc power level {level} out of range 0..255")
    return (short_addr << 9) | level


def encode_command(short_addr, opcode):
    """16-bit forward word for an addressed command (`0AAA AAAS`, S = 1)."""
    if not (0 <= short_addr < 64):
        raise ValueError(f"short address {short_addr} out of range 0..63")
    if not (0 <= opcode <= 0xFF):
        raise ValueError(f"command opcode {opcode} out of range 0..255")
    return (short_addr << 9) | 0x0100 | opcode


def forward_waveform(word, te_cycles=None):
    """Coalesced `(level, duration_cycles)` runs for a 16-bit forward frame
    (including its two idle-high stop bits = 4 * te_cycles), plus exact total
    frame duration `38 * te_cycles` from the start bit falling edge to EOF."""
    if not (0 <= word <= 0xFFFF):
        raise ValueError(f"forward word {word:#x} out of range 0..0xFFFF")
    half = round(TE) if te_cycles is None else int(te_cycles)
    if not (TE_MIN <= half <= TE_MAX):
        raise ValueError(f"half-bit {half} cycles outside [{ceil(TE_MIN)}, {floor(TE_MAX)}]")
    raw = cells(word, 16)
    runs = []
    for lvl in raw:
        if runs and runs[-1][0] == lvl:
            runs[-1] = (lvl, runs[-1][1] + half)
        else:
            runs.append((lvl, half))
    return runs


def decode_backward(symbols):
    """Decode 18 active Manchester half-bits (start bit + 8 MSB-first data bits)."""
    if len(symbols) != 18 or symbols[:2] != [0, 1]:
        raise ValueError("invalid backward frame length or start bit")
    word = 0
    for first, second in zip(symbols[2::2], symbols[3::2]):
        if first == second:
            raise ValueError("missing Manchester mid-bit transition")
        word = (word << 1) | second
    return word



def grade_backward_edges(edges, forward_eof_cycle, end_cycle):
    """Grade a control gear's backward-frame transitions `(cycle, new_level)`
    recorded while the bus was initially idle high (`1`) prior to `forward_eof_cycle`.

    Checks:
      1. First transition is the backward start-bit falling edge (`1 -> 0`),
         occurring within `[ceil(7 * TE), floor(22 * TE)]` cycles after
         `forward_eof_cycle` (no early low glitch during forward stop bits or
         pre-7-Te settling).
      2. Every Manchester pulse run satisfies `forward_run` (`1` or `2` half-bits
         within `[TE_MIN, TE_MAX]` per half-bit). When the last data bit is `1`
         (`[0, 1]`), its high second half merges into the trailing idle-high
         stop condition (`1 + 4 = 5` high half-bits, >= `ceil(5 * TE_MIN)`).
         When the last data bit is `0` (`[1, 0]`), its low second half ends with
         an observable rising stop edge followed by >= `ceil(4 * TE_MIN)` idle high.
      3. No spurious transitions occur after the backward stop begins up to `end_cycle`.
    """
    if not edges:
        raise ValueError("missing backward frame: no bus transitions observed")
    start_cycle, first_level = edges[0]
    if first_level != 0:
        raise ValueError(f"backward frame must start with falling edge (1 -> 0), got {first_level}")
    delay = start_cycle - forward_eof_cycle
    if not (BACKWARD_DELAY_MIN_CYCLES <= delay <= BACKWARD_DELAY_MAX_CYCLES):
        raise ValueError(
            f"backward start delay {delay} cycles after forward EOF outside "
            f"[{BACKWARD_DELAY_MIN_CYCLES}, {BACKWARD_DELAY_MAX_CYCLES}] (7..22 Te)"
        )

    symbols = []
    prev_cycle, level = start_cycle, 0
    idx = 1
    while len(symbols) < 18 and idx < len(edges):
        now_cycle, next_level = edges[idx]
        if next_level == level:
            raise ValueError(f"duplicate transition to level {next_level} at cycle {now_cycle}")
        if now_cycle <= prev_cycle:
            raise ValueError(f"non-monotonic edge timestamp {now_cycle} <= {prev_cycle}")
        count = forward_run(now_cycle - prev_cycle)
        symbols.extend([level] * count)
        prev_cycle, level = now_cycle, next_level
        idx += 1

    if len(symbols) == 17 and level == 1:
        # Final data bit is logical 1 ([0, 1]): its high second half merges seamlessly
        # with the two idle-high stop bits (total >= 5 * TE_MIN continuous high).
        if idx != len(edges):
            raise ValueError(
                f"spurious bus transition during backward final-one / stop bits at cycle {edges[idx][0]}"
            )
        high_hold = end_cycle - prev_cycle
        if high_hold < ceil(5 * TE_MIN):
            raise ValueError(
                f"backward final-one + stop high duration {high_hold} cycles < {ceil(5 * TE_MIN)}"
            )
        symbols.append(1)
    elif len(symbols) == 18 and level == 1:
        # Final data bit is logical 0 ([1, 0]): rose at stop start, must stay high >= 4 * TE_MIN.
        if idx != len(edges):
            raise ValueError(
                f"spurious bus transition during backward stop bits at cycle {edges[idx][0]}"
            )
        high_hold = end_cycle - prev_cycle
        if high_hold < ceil(STOP_HALF_BITS * TE_MIN):
            raise ValueError(
                f"backward stop high duration {high_hold} cycles < {ceil(STOP_HALF_BITS * TE_MIN)}"
            )
    else:
        raise ValueError(
            f"truncated or malformed backward frame ({len(symbols)} half-bits, end level {level})"
        )

    return decode_backward(symbols)
