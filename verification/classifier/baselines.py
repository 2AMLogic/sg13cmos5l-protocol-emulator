"""The two trivial classifiers every real result is read against (issue #864).

A scorer's numbers mean nothing without a floor.  These give two:

* ``AlwaysUnknown`` names nothing.  It never gives a wrong name, so its
  wrong-name rate is the floor every "safe" classifier ties with and its
  recognition rate is zero.
* ``BitWidthGuess`` looks at one number, the shortest pulse on the wires,
  and names the protocol whose typical shortest pulse is nearest on a
  logarithmic scale.  It never answers "unknown".  Its table is a few
  data-sheet values written down once, not fitted to any set, so it shows
  how far pulse width alone goes.

Both take a ``Waveform`` and return ``(answer, commit_ns)``: the protocol
name (``"unknown"``, or None for no answer) and the time it was committed,
or None.  That is the whole classifier interface; the scorer wraps it in a
``Result``.
"""

from __future__ import annotations

import math

from classifier import traces

#: (protocol, typical shortest pulse in ns).  UART at 115 200 baud, CAN at
#: 500 kbit/s, I2C Fast-mode's t_LOW, SPI at 2 MHz (half a period), the
#: WS2812B T0H.
TYPICAL_PULSE_NS = (
    ("ws2812", 400.0),
    ("spi", 250.0),
    ("i2c", 1250.0),
    ("can", 2000.0),
    ("uart", 8680.5556),
)


def shortest_pulse_ns(waveform) -> tuple:
    """``(ns, end_ns)`` of the shortest interval between two consecutive
    edges on any wire, or ``(None, None)`` when no wire has two edges.
    ``end_ns`` is when that pulse ended, the earliest moment the width
    was known."""
    best = (None, None)
    for wire in waveform.wires:
        ts = [t for t, _ in wire.edges]
        for a, b in zip(ts, ts[1:]):
            if best[0] is None or b - a < best[0]:
                best = (b - a, b)
    return best


class AlwaysUnknown:
    """Answers "unknown" at the first edge; on a line that never moves it
    gives no answer."""

    name = "always-unknown"

    def classify(self, waveform):
        first = waveform.first_edge_ns()
        return (traces.UNKNOWN, first) if first is not None else (None, None)


class BitWidthGuess:
    """Names the protocol whose typical shortest pulse is nearest, on a
    logarithmic scale, to the shortest pulse seen."""

    name = "bit-width"

    def classify(self, waveform):
        width, end = shortest_pulse_ns(waveform)
        if width is None:
            return (None, None)
        named = min(TYPICAL_PULSE_NS, key=lambda item: abs(math.log(item[1]) - math.log(width)))
        return (named[0], end)


BASELINES = (AlwaysUnknown, BitWidthGuess)
