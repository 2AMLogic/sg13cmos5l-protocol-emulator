"""Independent SPI device stateful-reply and MISO tri-state oracle (issue #893).

Kept in its own sibling module beside ``verification/reference_models/spi.py``
(like ``spi_flash.py``) so the existing SPI controller, SPI-flash boot,
gate-level, random-regression, and post-layout SDF evidence records that hash
``spi.py`` remain byte-exact.
"""

from __future__ import annotations

DEVICE_XOR_MASK = 0x5A
DEVICE_INITIAL_PREV = 0x00


class DeviceConversation:
    """Stateful SPI device reply oracle (`reply = prev_mosi ^ xor_mask`, issue #893).

    Starts with `prev_mosi = 0x00` so the first byte clocked after startup
    returns `0x5A` (`0x00 ^ 0x5A`). After every completed 8-bit MOSI byte `b`,
    `prev_mosi` becomes `b`, carrying across both multi-byte bursts under one
    `CS` assertion and single-byte transfers across separate `CS` windows. An
    aborted partial byte (`completed_bits` not a multiple of 8) leaves
    `prev_mosi` unchanged.
    """

    def __init__(self, prev_mosi: int = DEVICE_INITIAL_PREV, xor_mask: int = DEVICE_XOR_MASK):
        self.prev_mosi = prev_mosi & 0xFF
        self.xor_mask = xor_mask & 0xFF

    def peek_reply(self) -> int:
        return (self.prev_mosi ^ self.xor_mask) & 0xFF

    def exchange_burst(
        self, mosi_bytes: list[int], *, completed_bits: int | None = None
    ) -> list[int]:
        raw = [b & 0xFF for b in mosi_bytes]
        if completed_bits is None:
            full_bytes = len(raw)
        else:
            if completed_bits < 0 or completed_bits > 8 * len(raw):
                raise ValueError(
                    f"completed_bits={completed_bits} out of range for {len(raw)} byte(s)"
                )
            full_bytes = completed_bits // 8
        replies: list[int] = []
        for b in raw[:full_bytes]:
            replies.append(self.peek_reply())
            self.prev_mosi = b
        return replies


def check_device_miso_tristate(
    cs,
    uio_oe_events: list[tuple[float, int]],
    miso_bit: int,
    *,
    max_release_ns: float,
    t0: float = 0.0,
    t1: float = float("inf"),
) -> list[str]:
    """Verify an SPI device drives ONLY `1 << miso_bit` on 8-bit `uio_oe`,
    never enables its MISO driver while `CS` is high before an assertion, and
    releases `uio_oe` back to `0x00` within `max_release_ns` after `CS` rises.

    ``uio_oe_events`` is a chronologically ordered sequence of
    ``(time_ns, uio_oe_byte)`` transitions (unlike 1-bit ``Signal``, each value
    retains its full 8-bit ``uio_oe`` mask).
    """
    miso_mask = 1 << int(miso_bit)
    oe_list = [(float(t), int(v) & 0xFF) for (t, v) in uio_oe_events]
    if not oe_list:
        oe_list = [(0.0, 0x00)]

    def oe_at(ts: float) -> int:
        if ts < oe_list[0][0]:
            return 0x00
        val = oe_list[0][1]
        for tt, vv in oe_list:
            if tt <= ts:
                val = vv
            else:
                break
        return val

    cs_rises = sorted(t for (t, v) in cs.transitions if v == 1 and t >= t0)

    def latest_rise_at_or_before(ts: float) -> float | None:
        ans = None
        for r in cs_rises:
            if r <= ts + 1e-12:
                ans = r
            else:
                break
        return ans

    probe_times = [float(t0)]
    for t, _ in cs.transitions:
        if t0 <= t <= t1:
            probe_times.append(float(t))
            if t + 1e-6 <= t1:
                probe_times.append(float(t) + 1e-6)
    for t, _ in oe_list:
        if t0 <= t <= t1:
            probe_times.append(float(t))
            if t + 1e-6 <= t1:
                probe_times.append(float(t) + 1e-6)
    for r in cs_rises:
        after = r + float(max_release_ns) + 1e-6
        if t0 <= after <= t1:
            probe_times.append(after)
    if t1 < float("inf"):
        probe_times.append(float(t1))

    violations: list[str] = []
    for t in sorted(set(probe_times)):
        oe = oe_at(t)
        if oe & ~miso_mask:
            violations.append(
                f"non-MISO uio_oe bit driven: 0x{oe:02x} (allowed 0x00 or 0x{miso_mask:02x}) at {t:.1f}ns"
            )
        if cs.value_at(t) == 1 and (oe & miso_mask):
            last_rise = latest_rise_at_or_before(t)
            if last_rise is None:
                violations.append(
                    f"MISO driven (uio_oe=0x{oe:02x}) while CS is high before CS assertion at {t:.1f}ns"
                )
            elif (t - last_rise) > float(max_release_ns) + 1e-9:
                violations.append(
                    f"MISO release overdue: still uio_oe=0x{oe:02x} at {t:.1f}ns "
                    f"({t - last_rise:.1f}ns > {max_release_ns:.1f}ns after CS rise at {last_rise:.1f}ns)"
                )
    return violations
