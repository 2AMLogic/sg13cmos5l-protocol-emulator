"""Try the same set of wire tests on every observation. Never break ties by order."""
from . import bench, legacy, meters, pads, sensors

MODULES = (bench, legacy, meters, pads, sensors)
PINS = {k: v for m in MODULES for k, v in m.PINS.items()}
ALIASES = {k: v for m in MODULES for k, v in m.ALIASES.items()}


def identify(w):
    from . import digital, links_tx, marine, remotes, ring_tx, tty, video_tx
    if len(w.events) < 3:
        return {}
    candidates = {}
    for module in (*MODULES, digital, links_tx, marine, remotes, ring_tx, tty, video_tx):
        for profile, evidence in module.scan(w):
            if profile in candidates:
                raise ValueError(f"duplicate profile {profile}")
            candidates[profile] = evidence
    # Unstructured pulses and generic serial are fallback descriptions.
    for fallback in ("pulses", "overlap", "uart"):
        if len(candidates) > 1:
            candidates.pop(fallback, None)
    return candidates
