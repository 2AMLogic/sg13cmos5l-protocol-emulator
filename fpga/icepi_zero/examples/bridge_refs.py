#!/usr/bin/env python3
"""Regenerate the RTL traces that depend on the bridge's CRC read cycles."""
import json
from pathlib import Path
import tempfile

from capture_examples import HERE, STAMPS, inventory, records
from check_measurements import cases
import rtl


def main():
    examples, tests = inventory()
    refs = records()
    special = cases(crc_clocks=2)
    differences = {}
    with tempfile.TemporaryDirectory() as tmp:
        chip = rtl.build(Path(tmp))
        for name, case in tests.items():
            words = examples[name.split(".")[0]].words()
            actual = rtl.run(chip, words, case, icp2=True)
            if name in STAMPS:
                special[name].check(actual)
                differences[name] = actual.events
            else:
                rtl.compare(rtl.Trace([tuple(e) for e in refs[name]["events"]]), actual)
            print(f"PASS {name}", flush=True)
    if set(differences) != STAMPS:
        raise ValueError("timestamp coverage changed")
    (HERE / "icp2_stamps.json").write_text(json.dumps(differences, indent=2) + "\n")


if __name__ == "__main__":
    main()
