"""Labelled bus recordings and the scorer for the classifier contest (issue #864).

The trace format, the split between training and test data and the rules
the scorer applies are described in `README.md` beside this file.  The
modules are imported as `classifier.<name>` with `verification/` on
`sys.path` (the tests and the two command-line entry points arrange that).

`reference_models` sits in `verification/` as a top-level package, so
importing this one puts that directory on `sys.path` as well.
"""

import sys as _sys
from pathlib import Path as _Path

_VERIFICATION = str(_Path(__file__).resolve().parent.parent)
if _VERIFICATION not in _sys.path:
    _sys.path.insert(0, _VERIFICATION)
