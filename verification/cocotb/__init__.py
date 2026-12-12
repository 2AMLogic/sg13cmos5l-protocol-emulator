"""Transparent package guard so `verification/cocotb/` never shadows the
installed `cocotb` package as an empty PEP 420 namespace package when
`verification/` is on `sys.path`.

- When real `cocotb` is installed (under `klt functional-verification`), loads
  the real `cocotb` package into `sys.modules['cocotb']` and mirrors its
  attributes and `__path__`.
- When `cocotb` is not installed (under stdlib-only `npm run lint`), removes
  the partial module entry and raises `ModuleNotFoundError` so stdlib tests
  that probe `import cocotb` skip cleanly.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

_THIS_PARENT = Path(__file__).resolve().parent.parent
_SEARCH_PATHS = []
for _entry in sys.path:
    try:
        if Path(_entry or ".").resolve() == _THIS_PARENT:
            continue
    except OSError:
        pass
    _SEARCH_PATHS.append(_entry)

_REAL_SPEC = importlib.machinery.PathFinder.find_spec("cocotb", _SEARCH_PATHS)
if _REAL_SPEC is None or _REAL_SPEC.loader is None:
    sys.modules.pop(__name__, None)
    raise ModuleNotFoundError("No module named 'cocotb'", name="cocotb")

_REAL_MOD = importlib.util.module_from_spec(_REAL_SPEC)
sys.modules[__name__] = _REAL_MOD
_REAL_SPEC.loader.exec_module(_REAL_MOD)
globals().update(_REAL_MOD.__dict__)
