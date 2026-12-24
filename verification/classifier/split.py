"""The validation split carved out of the training set (issue #868).

There is no validation set in ``generate.py``: the committed sets are
training and test, and the test set belongs to #869's one-shot comparison.
Tuning here (choosing the quantisation scale, the stop margin and the tree's
size) needs data the weights were not fitted on, so one in five training
traces is held out by a fixed rule that depends on nothing but the trace's
own index:

* **fit**: traces whose index mod 5 is 0 to 3 (2880 of 3600);
* **validation**: index mod 5 is 4 (720).

The rule is applied per kind, so every kind keeps its share in both.  The
weights are fitted on the fit split and never on the validation split; the
validation numbers are the ones ``compare.py`` reports.  Whether to refit on
all 3600 before #869's run is left open there.
"""

from __future__ import annotations

VALIDATION_MOD = 5
VALIDATION_REM = 4

FIT, VALIDATION = "fit", "validation"


def index_of(trace_id: str) -> int:
    """The generator's index at the end of a trace id (``...-00123``)."""
    return int(trace_id.rsplit("-", 1)[1])


def is_validation(trace_id: str) -> bool:
    return index_of(trace_id) % VALIDATION_MOD == VALIDATION_REM


def carve(trace_set):
    """``(fit traces, validation traces)`` in the set's own order."""
    fit, validation = [], []
    for trace in trace_set:
        (validation if is_validation(trace.trace_id) else fit).append(trace)
    return fit, validation
