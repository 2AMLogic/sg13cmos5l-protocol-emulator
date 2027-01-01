"""Connect only the bus, never an example's decoded outputs, to the observer."""
import json
from pathlib import Path
from random import Random
import sys

from .common import Wave, project

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parent), str(ROOT / "verification")]
import capture_examples  # noqa: E402
from classifier import roster  # noqa: E402
from lab import inventory  # noqa: E402

SEED = 501229
# Keys match the 16 original program-table anchors. Two extra test profiles
# are outside that roster, including one previously used as a negative.
ORIGINAL = dict(zip(roster.MEMBERS, (
    "uart_tx", "can_2a", "i2c_fast", "midi_tx", "dmx512_tx", "ws2812", "i2s_tx", "modbus_rtu",
    "ps2_device", "spi_mode0_burst3", "onewire_master", "dali_master", "swd_probe", "nec_ir",
    "jtag_probe", "usb_ls_tx"), strict=True))
EXTRAS = ("usb_fs", "eth_10bt")


def from_wires(wires):
    # Quantize all changes on one clock into a single new logic level.
    packed = sum(line[0] << i for i, line in enumerate(wires))
    events = {0: packed}
    for ns, i, value in sorted((t, i, v) for i, (_, edges) in enumerate(wires) for t, v in edges):
        packed = (packed & ~(1 << i)) | (value << i)
        events[(ns+19)//20] = packed
    out = []
    for tick, levels in events.items():
        if not out or levels != out[-1][1]:
            out.append((tick, levels))
    return Wave(len(wires), tuple(out))


def generated(seed=SEED):
    """New clean traffic before channel impairments, never the frozen test set."""
    rng = Random(seed)
    for label in (*ORIGINAL, *EXTRAS):
        yield label, from_wires(roster.build(label, Random(rng.getrandbits(64))).wires)


def library(pins, unit):
    """Recheck the raw FPGA replies before using them as stimulus for the sampler."""
    examples, cases = inventory()
    if pins.keys() != examples.keys():
        raise ValueError(f"missing or unknown patch cords {pins.keys() ^ examples.keys()}")
    raw = json.loads((ROOT / "site/sample/icepi.json").read_text())
    run, = [r for r in raw["runs"] if r["unit"] == unit and r["fixture"] == "replay"]
    traces = capture_examples.regrade_run(run)
    if traces.keys() != cases.keys():
        raise ValueError("incomplete input archive")
    for case, trace in traces.items():
        yield case, project(pins[case.split(".")[0]], trace.events, cases[case].inputs)
