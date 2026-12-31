"""Regrade the 12 archived SDF runs and reassemble their generated TX fixtures."""
import hashlib
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(p).resolve()) for p in ("flow", "verification", "firmware/tools")]
import post_layout_protocols
import sdf_protocol_uart_tx as tx
import asm

ROOT = Path("verification/records/post-layout-sdf-regression/artifacts/20261228-204700-222e0d4")


def main():
    checked = 0
    for summary in sorted(ROOT.glob("*-results.json")):
        for expected in json.loads(summary.read_text())["runs"]:
            corner, protocol = expected["corner"], expected["protocol"]
            prefix = f"{corner}-{protocol}-"
            envelope = json.loads((ROOT / (prefix + "klt-functional-verification.published.json")).read_text())
            report = json.loads((ROOT / (prefix + "protocol-report.json")).read_text())
            grade = post_layout_protocols.grade(protocol, corner, envelope, expected["run_rc"],
                                                report, expected["elapsed_s"])
            assert grade == expected and grade["verdict"] == "pass", (corner, protocol)
            if protocol == "uart_tx":
                images = report["measurements"]["uart_tx_template_drift"]["images"]
                assert len(images) == len(tx.TEMPLATE_RATES)
                for index, period in enumerate(tx.TEMPLATE_RATES):
                    case = tx.template_case(period, index)
                    hex_bytes = asm.render_hex(case.assemble()).encode()
                    assert hashlib.sha256(hex_bytes).hexdigest() == images[index]["source"]["hex_sha256"]
            checked += 1
            print(corner, protocol, grade["verdict"])
    assert checked == 12


if __name__ == "__main__":
    main()
