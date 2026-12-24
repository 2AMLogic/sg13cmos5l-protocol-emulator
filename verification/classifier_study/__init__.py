"""Study harness for 'Compress or Train Small?' (issue #917, epic #909).

Standard-library-only package providing:
- `harness`: uniform method interface, study-only splits, contest test-set
  fence, trial and CPU-time tuning budget enforcement, `#864` scoring, and
  reproducible plain-data outputs;
- `export`: ISA firmware generation and real word counting through
  `firmware/tools/asm.py` (plus modelled counting for `> 256`-word ablation
  budgets);
- `equivalence`: exhaustive update-step equivalence checking against
  `verification/reference_models/isa.py::Machine` across every quantised
  input and state.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_VERIFICATION = str(_Path(__file__).resolve().parent.parent)
if _VERIFICATION not in _sys.path:
    _sys.path.insert(0, _VERIFICATION)

_FIRMWARE_TOOLS = str(_Path(__file__).resolve().parent.parent.parent / "firmware" / "tools")
if _FIRMWARE_TOOLS not in _sys.path:
    _sys.path.insert(0, _FIRMWARE_TOOLS)
