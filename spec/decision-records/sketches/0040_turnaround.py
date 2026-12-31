#!/usr/bin/env python3
"""Count EP0 response paths using the assembler's cycles and branch addresses.

Run from any directory. Times are differences between executing clock edges.
Each branch choice names a taken destination on the successful path. The
three producer/consumer polling delays are independent conservative ranges.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "firmware/tools"))
import asm


class Listing:
    def __init__(self, path):
        self.code = asm.assemble_file(path).instructions
        self.source = path.read_text().splitlines()
        self.labels = {}
        for i, line in enumerate(self.source, 1):
            label = line.split(";")[0].strip()
            if label.endswith(":"):
                self.labels[label[:-1]] = next(ins.addr for ins in self.code if ins.line_no > i)

    def instruction(self, label, text):
        """Find the first named instruction at or after a label."""
        return next(i.addr for i in self.code[self.labels[label]:]
                    if self.source[i.line_no - 1].split(";")[0].strip().split() == text.split())

    def count(self, start, stop, taken=()):
        pc = start
        clocks = 0
        while pc != stop:
            ins = self.code[pc]
            clocks += ins.cycles
            if clocks > 256:
                raise ValueError(f"unexpected loop at PC {pc:02x}")
            target = ins.word & 0xff
            if ins.mnemonic == "JMP" or (ins.mnemonic in ("BZ", "BNZ")
                                         and target in [self.labels[key] for key in taken]):
                pc = target
            else:
                pc += 1
        return clocks


def main():
    banks = ROOT / "verification/cocotb"
    device = banks / "usb_ls_device"
    ctl = Listing(device / "ep0_control.asm")
    line = Listing(banks / "usb_ls_rx/usb_ls_rx_e1_line.asm")
    byte = Listing(device / "ep2_bytes.asm")
    packet = Listing(device / "ep3_packets.asm")
    # First sampled J to E1 end write. The initial sample has <3 clocks of phase.
    j = line.count(line.labels["se0wait"], line.instruction("se0wait", "WCTL MBOX_DATA, R0"))
    pop2 = byte.instruction("poll", "RCTL R0, MBOX_DATA")
    send2 = byte.instruction("report", "WCTL MBOX_DATA, R0")
    eop = [byte.count(pop2, send2, ("event", "aligned")), byte.count(pop2, send2, ("event",))]
    pop3 = packet.instruction("poll_tag", "RCTL R0, MBOX_DATA")
    pop0 = ctl.instruction("poll", "RCTL R2, MBOX_DATA")
    issue = ctl.instruction("reply", "WCTL MBOX_DATA, R0")
    first_k = byte.instruction("bit", "OUT UIO_OUT, R1")
    transmit = byte.count(pop2, first_k, ("event", "transmit"))
    print(f"J guard {j}, aligned/dribble ends {eop}, TX command pop to first K {transmit}")
    print("response                      E3    E0    best   worst (clocks)")
    # E0 polls every 8 clocks, E2 and E3 every 3. One clock for a
    # preceding write to become visible, then three instructions to the pop.
    # E2 receives twice: from E1 at EOP, then from E0 at TX start.
    polls_low = 4 * 4
    polls_high = 3 * 6 + 11
    for name, end_branch, control_branch in [
            ("device descriptor setup", ["setup_data"], ["device"]),
            ("config descriptor setup", ["setup_data"], []),
            ("no-data descriptor setup", ["setup_data"], ["empty_read"]),
            ("address/config setup", ["setup_data"], ["write_setup"]),
            ("IN eight-byte data", [], ["token"]),
            ("IN short data", [], ["token", "short_in"]),
            ("IN zero-length status", [], ["token", "status_in"]),
            ("OUT status data", ["status_data", "status_ok"], ["out_status"])]:
        dest = "send" if "status_ok" in end_branch else "with_arg"
        e3 = packet.count(pop3, packet.instruction(dest, "WCTL MBOX_DATA, R0"), ["end", *end_branch])
        e0 = ctl.count(pop0, issue, control_branch)
        fixed = j + e3 + e0 + transmit
        early = fixed + min(eop) + polls_low
        late = fixed + max(eop) + polls_high + 3
        print(f"{name:28} {e3:4}  {e0:4}   {early:4}    {late:4}")


if __name__ == "__main__":
    main()
