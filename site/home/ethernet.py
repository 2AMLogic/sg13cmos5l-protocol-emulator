"""Re-read the routed S.6 Ethernet traces and retain the edges of the UDP payload."""

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "verification"))
from reference_models.ethernet_10bt import decode, udp_payload  # noqa: E402

RECORD = "20261230-182242-be9d350"
SUITE = ROOT / "verification/records/post-layout-sdf-regression"
CORNERS = {
    "nom_slow_1p08V_125C": "Slow · 1.08 V · 125 °C",
    "nom_typ_1p20V_25C": "Typical · 1.20 V · 25 °C",
    "nom_fast_1p32V_m40C": "Fast · 1.32 V · −40 °C",
}


def payload_trace(report, corner):
    """Decode using each line's transition times in turn. Keep both timings for display."""
    trace = report["measurements"]["eth_10bt_td_skew"]
    if (report["protocol"] != "eth_10bt" or report["contract_violation_count"]
            or trace["corner"] != corner or not trace["aligned"] or trace["failures"]
            or not trace["within_sta_bound"] or trace["clock_period_ps"] != 16666
            or trace["cycles_per_half_bit"] != 3 or trace["half_bit_ps"] != 50000):
        raise ValueError(f"unexpected S.6 timing in {corner}")
    start, end = trace["unpaired"]
    if (start["pin"], end["pin"]) != ("uio_out", "uo_out"):
        raise ValueError("expected TD− to leave idle first and TD+ to return to idle")
    pairs = trace["pairs"]
    skew = max(abs(p["t_p_ps"] - p["t_n_ps"]) for p in pairs)
    if skew != trace["max_skew_ps"] or skew > trace["sta_bound_ps"]:
        raise ValueError("edge separation disagrees with the timing record")

    # Each paired launch toggles both lines. Use the first and last unpaired
    # events as the boundaries. The receiver checks the preamble, FCS and IP header.
    frames = []
    for key in ("t_p_ps", "t_n_ps"):
        changes = [(start["t_ps"], 0, 1)]
        changes.extend((p[key], i % 2, 1 - i % 2) for i, p in enumerate(pairs, 1))
        changes.append((end["t_ps"], 0, 0))
        frames.append(decode(changes)[0])
    port, payload = udp_payload(frames[0])
    decoded = trace["decoded"]
    if (frames[0] != frames[1] or len(frames[0]) != decoded["octets"] or len(frames[0]) != 64
            or port != decoded["udp_port"] or payload.hex() != decoded["payload_hex"]
            or not payload or not payload.decode("ascii").isprintable()):
        raise ValueError("the two lines and the saved receiver must agree")

    # Eight preamble/SFD bytes, then 14 Ethernet, 20 IPv4 and 8 UDP header bytes.
    # Retain the real propagation delay from the launching clock to each output.
    byte_ps = 8 * 2 * trace["cycles_per_half_bit"] * trace["clock_period_ps"]
    origin = start["edge_ps"] + (8 + 14 + 20 + 8) * byte_ps
    edges = [[p["t_p_ps"] - origin, p["t_n_ps"] - origin] for p in pairs
             if origin <= p["edge_ps"] < origin + len(payload) * byte_ps]
    initial = sum(p["edge_ps"] < origin for p in pairs) % 2
    return {"label": CORNERS[corner], "skew": skew, "edges": edges, "initial": initial,
            "message": payload.decode("ascii"), "bytePs": byte_ps}


def load():
    """Only publish data tied to the three passing, delay-annotated runs."""
    record = (SUITE / "records" / f"{RECORD}.md").read_text(encoding="utf-8")
    meta = json.JSONDecoder().raw_decode(record.split("<!-- record-meta", 1)[1].lstrip())[0]
    hashes = {i["path"]: i["content_hash"] for i in meta["provenance"]["inputs"]}

    def read(name):
        path = SUITE / "artifacts" / RECORD / name
        data = path.read_bytes()
        if hashes[path.relative_to(ROOT).as_posix()] != "sha256:" + hashlib.sha256(data).hexdigest():
            raise ValueError(f"Ethernet evidence changed: {name}")
        return json.loads(data)

    results = read("results.json")
    runs = results["runs"]
    if (results["overall"] != "pass" or len(runs) != len(CORNERS)
            or {r["corner"] for r in runs} != set(CORNERS)
            or any(r["protocol"] != "eth_10bt" or r["status"] != "pass" or not r["sdf_annotated"]
                   for r in runs)):
        raise ValueError("missing passing Ethernet simulation")
    traces = [payload_trace(read(c + "-protocol-report.json"), c) for c in CORNERS]
    if len({t["message"] for t in traces}) != 1:
        raise ValueError("Ethernet payload differs between timing corners")
    return traces
