"""Independent seeded time-base for simulated bus devices (issue #879).

Schedules device bit boundaries and sample instants in real picoseconds/nanoseconds
using each device's own oscillator offset (`clock_offset_ppm`) and uniform edge
jitter (`jitter_ns`), driven by a dedicated `random.Random(seed)` generator.
Nothing here is quantized to or derived from the DUT's core clock cycle period.
"""

from __future__ import annotations

import random


class DeviceTimebase:
    """Per-device oscillator model with deterministic seeded jitter."""

    def __init__(
        self,
        nominal_bit_period_ns: float,
        *,
        seed: int = 0,
        clock_offset_ppm: float = 0.0,
        jitter_ns: float = 0.0,
    ) -> None:
        if nominal_bit_period_ns <= 0.0:
            raise ValueError(f"nominal_bit_period_ns must be > 0, got {nominal_bit_period_ns}")
        freq_scale = 1.0 + float(clock_offset_ppm) * 1e-6
        if freq_scale <= 0.0:
            raise ValueError(f"clock_offset_ppm={clock_offset_ppm} yields non-positive frequency")
        eff_ns = float(nominal_bit_period_ns) / freq_scale
        if jitter_ns < 0.0 or jitter_ns >= 0.45 * eff_ns:
            raise ValueError(
                f"jitter_ns={jitter_ns} must be in [0, {0.45 * eff_ns:.3f}) ns "
                "so adjacent edges cannot invert"
            )
        self.nominal_bit_period_ns = float(nominal_bit_period_ns)
        self.seed = int(seed)
        self.clock_offset_ppm = float(clock_offset_ppm)
        self.jitter_ns = float(jitter_ns)
        self.effective_bit_period_ns = eff_ns
        self.effective_bit_period_ps = eff_ns * 1000.0
        self._rng = random.Random(self.seed)

    @classmethod
    def from_offset_pct(
        cls,
        nominal_bit_period_ns: float,
        *,
        seed: int = 0,
        offset_pct: float = 0.0,
        jitter_pct: float = 0.0,
    ) -> "DeviceTimebase":
        """Construct from percentage frequency offset and percentage-of-bit jitter."""
        ppm = float(offset_pct) * 1e4
        eff_ns = float(nominal_bit_period_ns) / (1.0 + ppm * 1e-6)
        return cls(
            nominal_bit_period_ns,
            seed=seed,
            clock_offset_ppm=ppm,
            jitter_ns=eff_ns * (float(jitter_pct) / 100.0),
        )

    def reset(self) -> None:
        """Reset the seeded PRNG to reproduce the exact edge stream from t=0."""
        self._rng = random.Random(self.seed)

    def draw_jitter_ps(self) -> int:
        """Draw one uniform jitter offset in integer picoseconds."""
        if self.jitter_ns <= 0.0:
            return 0
        amp_ps = self.jitter_ns * 1000.0
        return round(self._rng.uniform(-amp_ps, amp_ps))

    def sample_offset_ps(self, sample_pct: float = 50.0, *, period_scale: float = 1.0) -> int:
        """Offset in picoseconds from a bit's start to its sample point."""
        return max(1, round(self.effective_bit_period_ps * period_scale * (sample_pct / 100.0)))

    def bit_period_ps(self, *, period_scale: float = 1.0) -> int:
        """One effective bit period in integer picoseconds."""
        return max(2, round(self.effective_bit_period_ps * period_scale))

    def schedule_frame_edges_ps(
        self,
        t0_ps: int,
        n_bits: int,
        *,
        period_scale: float = 1.0,
    ) -> list[int]:
        """Return `n_bits + 1` monotonically increasing bit-boundary timestamps (ps).

        Boundary `k` sits at `t0_ps + k * effective_bit_period_ps * period_scale`
        displaced by an independent seeded jitter draw in `[-jitter_ns, +jitter_ns]`.
        """
        if n_bits < 1:
            raise ValueError(f"n_bits must be >= 1, got {n_bits}")
        base_ps = int(t0_ps)
        eff_ps = self.effective_bit_period_ps * period_scale
        edges: list[int] = []
        for k in range(n_bits + 1):
            nominal = base_ps + round(k * eff_ps)
            jitter = self.draw_jitter_ps()
            candidate = nominal + jitter
            if k == 0:
                candidate = max(base_ps, candidate)
            else:
                candidate = max(edges[-1] + 1, candidate)
            edges.append(candidate)
        return edges
