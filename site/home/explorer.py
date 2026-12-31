"""Generate a self-contained program table and oscilloscope from the checked captures."""
from html import escape
import json
from pathlib import Path
import re
import sys

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[1]
sys.path.insert(0, str(ROOT / "firmware/examples/protocols"))

sys.path.insert(0, str(ROOT / "fpga/icepi_zero/examples"))
import capture_examples  # noqa: E402
from lab import GROUPS, captures, image, inventory  # noqa: E402
import asm  # noqa: E402
from autoscan.sources import ORIGINAL  # noqa: E402

# The same representative program per family that the home page links.
ROUTED = {
    "uart_tx": "Send a byte with start and stop bits. The chip also has a receive program.",
    "spi_mode0_burst3": "Clock a three-byte burst in mode 0. Separate programs cover the other modes.",
    "i2c_fast": "Drive a Fast-mode transaction on an open-drain bus.",
    "ws2812": "Encode LED color values as timed pulses on one wire.",
    "ps2_device": "Generate the clock and data for a device-side frame.",
    "swd_probe": "Exchange debug requests and data with a target.",
    "usb_ls_tx": "Transmit low-speed USB packets with bit stuffing.",
    "can_2a": "Send and receive standard frames with 11-bit identifiers.",
    "onewire_master": "Reset the bus and exchange bits in timed slots.",
    "modbus_rtu": "Receive a request and send a response with CRC-16.",
    "dmx512_tx": "Send lighting levels after the break and mark. A second program receives.",
    "dali_master": "Send a forward frame and listen for a reply.",
    "midi_tx": "Transmit channel messages over the serial interface.",
    "nec_ir": "Gate an infrared carrier to send a command.",
    "i2s_tx": "Transmit stereo audio. The signal lab also tests a receiver and a slot format detector.",
    "jtag_probe": "Navigate the TAP state machine and shift data.",
}


def regrade(path):
    data = json.loads(path.read_text())
    measured = capture_examples.regrade(path)
    # The two isolated replays cover every example. In addition, the normal
    # board runs the cases that do not need a synthetic input stream.
    _, cases = inventory()
    expected = {("A", "stock"): {k for k, c in cases.items() if not c.inputs},
                ("A", "replay"): set(cases), ("B", "replay"): set(cases)}
    actual = {(run["unit"], run["fixture"]): set(run["cases"]) for run in data["runs"]}
    if actual != expected:
        raise ValueError("missing FPGA captures")
    if len({run["bitstream"] for run in data["runs"] if run["fixture"] == "replay"}) != 1:
        raise ValueError("FPGA replay builds differ")
    return measured


def render(protocols, repo, measured):
    examples, cases = inventory()
    if set(ROUTED) != {item[2] for item in protocols}:
        raise ValueError("update the explorer descriptions for the home page programs")
    root = f"{repo}/blob/main/firmware"
    suite = f"{root}/examples/protocols"
    assets, rows, catalog = {}, [], {}
    profiles = {name: label for label, name in ORIGINAL.items()}

    def add(key, name, rate, role, group, source, firmware, content, assembly, records=None, pins=""):
        if key in assets or not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise ValueError(f"duplicate or unsafe program key {key}")
        if not source.startswith(("https://", "http://")):
            raise ValueError(f"missing reference for {key}")
        assets[key] = {"hex": content, "assembly": assembly, "records": records}
        label = GROUPS.get(group, "Contest programs")
        catalog.setdefault(label, []).append((key, name, rate))
        on_board = [n for n in records or () if n in measured]
        evidence = "FPGA + RTL" if on_board else "RTL" if records else "RTL + layout"
        proof = "fpga" if on_board else "rtl" if records else "layout"
        docs = f'<a href="{escape(source)}">Reference</a>' if records else f'<a href="{repo}#protocols">Test coverage</a>'
        pins_line = f'<p>{escape(pins)}</p>' if pins else ""
        plots = '<p class="history">The 256-word routed layout was simulated with wire delays at three voltage and temperature corners. See the coverage table for the individual tests.</p>'
        if records:
            if on_board and set(on_board) != set(records):
                raise ValueError(f"incomplete FPGA cases for {key}")
            board_link = (f'<a class="scope" href="demo/captures.html#{key}">Open FPGA capture ↗</a>'
                          if on_board else "")
            choices = "".join(f'<option value="{escape(n)}">{escape(n)}</option>' for n in records)
            plots = (f'<div class="capture"><div class="controls"><label>Test case <select>{choices}</select></label>'
                     '<button type="button" class="inputs" aria-pressed="false">View inputs</button></div>'
                     '<div class="plot"></div><div class="controls">'
                     f'<button class="download" data-type="json">Save RTL trace .json</button>{board_link}</div></div>')
        rows.append(f"""<details class="item" id="{key}" data-group="{group}" data-proof="{proof}">
<summary><span class="identity"><strong>{escape(name)}</strong><small>{label}</small></span>
<span class="rate">{escape(rate)}</span><span class="role">{escape(role)}</span>
<span class="proof">{evidence}</span></summary>
<div class="more"><div><code>{key}</code><p>{len(content.splitlines()):,} words</p>{pins_line}
<div class="links"><a href="{firmware}">Source</a>{docs}<a href="demo/identify.html#{profiles.get(key, key)}">Identify signal ↗</a><a href="#{key}">Permalink</a></div>
<div class="actions"><button class="download" data-type="hex">Download .hex</button>
<button class="view" aria-expanded="false" aria-controls="src-{key}">Show assembly</button></div></div>{plots}</div>
<div hidden class="listing" id="src-{key}"></div></details>""")

    for group in GROUPS:
        for ex, words, records in captures(group):
            add(ex.key, ex.name, ex.rate, ex.role, group, ex.source, f"{suite}/{group}.py",
                image(words), {f"p{i}.asm": src for i, src in enumerate(ex.sources)}, records, ex.pins)
    for name, rate, key, _ in protocols:
        path = f"asm/{key}.asm"
        file = ROOT / "firmware" / path
        content = asm.render_hex(asm.assemble_file(file))
        if content != (ROOT / "firmware/build" / f"{key}.hex").read_text(encoding="ascii"):
            raise ValueError(f"{key}: regenerated program differs from the released image")
        rate += {"nec_ir": " carrier", "i2s_tx": " bit clock"}.get(key, "")
        add(key, name, rate, ROUTED[key], "contest", repo, f"{root}/{path}",
            content, {file.name: file.read_text(encoding="utf-8")})
    if len(assets) != len(examples) + len(protocols):
        raise ValueError("missing programs")
    groups = {**GROUPS, "contest": "Contest programs"}
    if set(measured) - set(cases):
        raise ValueError("unknown FPGA case")
    values = dict(FPGACASES=str(len(measured)), ROWS="\n".join(rows), GUIDE=f"{suite}/README.md", NP=str(len(protocols)),
                  GROUPS="".join(f'<option value="{k}">{v}</option>' for k, v in groups.items()),
                  EXAMPLES=str(len(examples)), CASES=str(len(cases)), TOTAL=str(len(assets)),
                  DATA=json.dumps(assets, separators=(",", ":")).replace("<", "\\u003c"))
    template = (HOME / "protocols.html").read_text(encoding="utf-8")
    page = re.sub(r"@@([A-Z_]+)@@", lambda m: values[m[1]], template)
    if set(re.findall(r'data-key="([a-z0-9_]+)"', page)) - examples.keys():
        raise ValueError("unknown featured program")
    if re.search(r'<(?:script|link|img)\b[^>]*(?:src|href)="https?://', page):
        raise ValueError("the explorer must load locally")
    return page, catalog
