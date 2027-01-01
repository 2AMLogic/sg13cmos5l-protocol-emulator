#!/usr/bin/env python3
"""Compare the exact archived lane-link source with the corrected RTL.

Framed receive compares every output. Raw receive compares the chip-visible
lanes and status and the independent transmitter; rx_up and rx_error are
intentionally changed in raw mode. The RTL initializes the compared state
identically on reset. The Icarus bench covers mode changes, which are not
within these constant-mode equivalence checks.
"""
import hashlib
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[5]
OLD_REVISION = "3bdfe8199b1a867b3a9627d5af86eb2eed451b4c"
SOURCE = "fpga/icepi_zero/lane_link.v"
OLD_SHA256 = "b880c4e7f302ea49bc747b01873c09a8c7606e70e5fb9c368d346480adc85b60"


def wrapper(prefix, mode):
    outs = "output tx_wire, output [3:0] rx_lanes, output [3:0] rx_status"
    ports = ".tx_wire(tx_wire), .rx_lanes(rx_lanes), .rx_status(rx_status)"
    if mode == "framed":
        outs += ", output rx_up, output rx_error"
        ports += ", .rx_up(rx_up), .rx_error(rx_error)"
    raw = int(mode == "raw")
    return f"""module {prefix}_{mode}(
    input clk, rst_n, enable, raw_tx, rx_wire,
    input [3:0] tx_lanes, tx_status, {outs});
  {prefix}_lane_link dut(.clk(clk), .rst_n(rst_n), .enable(enable),
    .raw_rx(1'b{raw}), .raw_tx(raw_tx), .rx_wire(rx_wire),
    .tx_lanes(tx_lanes), .tx_status(tx_status), {ports});
endmodule
"""


def main():
    old = subprocess.check_output(["git", "show", f"{OLD_REVISION}:{SOURCE}"], cwd=ROOT)
    new = (ROOT / SOURCE).read_bytes()
    assert hashlib.sha256(old).hexdigest() == OLD_SHA256
    print(subprocess.check_output(["yosys", "-V"], text=True).strip())
    print("Archived source SHA-256:", OLD_SHA256)
    print("Corrected source SHA-256:", hashlib.sha256(new).hexdigest())
    with tempfile.TemporaryDirectory() as directory:
        p = Path(directory)
        for name, data in (("old", old), ("new", new)):
            (p / f"{name}.v").write_bytes(data.replace(b"module lane_link #", f"module {name}_lane_link #".encode()))
        (p / "wrappers.v").write_text("".join(wrapper(prefix, mode)
                                            for mode in ("framed", "raw") for prefix in ("old", "new")))
        for mode in ("framed", "raw"):
            script = ("read_verilog old.v new.v wrappers.v; proc; "
                      f"flatten old_{mode} new_{mode}; opt; "
                      f"equiv_make old_{mode} new_{mode} equiv; hierarchy -top equiv; "
                      "equiv_simple; equiv_induct -seq 4; equiv_status -assert")
            result = subprocess.run(["yosys", "-Q", "-T", "-p", script], cwd=p,
                                    check=True, capture_output=True, text=True)
            print(mode)
            print("\n".join(result.stdout.splitlines()[-12:]).strip())


if __name__ == "__main__":
    main()
