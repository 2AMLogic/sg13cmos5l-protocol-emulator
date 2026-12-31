#!/usr/bin/env python3
"""Build the product literature.

    python3 docs/product/build.py            write gen/*.tex from the checked sources, then build the PDFs
    python3 docs/product/build.py --tables   only write gen/*.tex (no TeX needed)
    python3 docs/product/build.py --check    fail if gen/*.tex does not match the sources

The instruction and register tables come from docs/submission/architecture.md, which
scripts/check_architecture.py compares with the assembler and the ISA model. Word
counts come from firmware/build/*.cycles.txt. The PDFs need XeLaTeX.
"""
import csv
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DOCS = ("datasheet", "programming-guide", "product-brief")

# protocol, role, images, rate at 50 MHz. The words column is read from the build.
LIBRARY = [
    ("UART 8N1", "Transmit", "uart_tx uart_tx_115200 uart_tx_9600", "9600 baud to 1 Mbaud"),
    ("UART 8N1", "Receive", "uart_rx uart_rx_115200 uart_rx_9600", "9600 baud to 1 Mbaud"),
    ("SPI modes 0 to 3", "Controller", "spi_mode0 spi_mode1 spi_mode2 spi_mode3 spi_mode0_burst3", "12.5 MHz write, 5 MHz full duplex"),
    ("SPI modes 0 to 3", "Device", "spi_device_mode0 spi_device_mode1 spi_device_mode2 spi_device_mode3", "34 to 38 cycles per bit"),
    ("I²C", "Controller", "i2c_std i2c_fast i2c_std_sr i2c_std_sr_poll i2c_fast_sr i2c_fast_sr_poll", "100 kHz and 400 kHz"),
    ("I²C", "Target", "i2c_target", "Follows the controller"),
    ("CAN 2.0A", "Node", "can_2a", "125 kbit/s"),
    ("JTAG", "Controller", "jtag_probe", "5.56 MHz scan"),
    ("Arm SWD", "Debug probe", "swd_probe", "5.56 MHz"),
    ("USB 1.1 low speed", "Packet transmit", "usb_ls_tx", "1.515 Mbit/s"),
    ("1-Wire", "Controller", "onewire_master", "15.0 to 16.6 kbit/s"),
    ("1-Wire", "Device", "onewire_device", "Follows the controller"),
    ("Modbus RTU", "Server, client", "modbus_rtu modbus_client", "115.2 kbaud"),
    ("DMX512", "Transmit, receive", "dmx512_tx dmx512_rx", "250 kbaud"),
    ("DALI", "Control device", "dali_master", "1200 bit/s"),
    ("MIDI 1.0", "Transmit, receive", "midi_tx midi_rx", "31.25 kbaud"),
    ("I²S", "Transmit, receive", "i2s_tx i2s_rx", "3.125 MHz bit clock (transmit)"),
    ("WS2812B", "Transmit, receive", "ws2812 ws2812_rx", "793.7 kbit/s"),
    ("PS/2", "Device, host", "ps2_device ps2_host", "12.2 to 12.4 kHz"),
    ("NEC infrared", "Transmit, receive", "nec_ir nec_ir_rx", "38 kHz carrier"),
    ("10BASE-T Ethernet", "Transmit", "eth_10bt_p eth_10bt_n", "10 Mbit/s, two engines, 60 MHz clock"),
]


def tex(s):
    """Markdown table text to LaTeX."""
    out = []
    for i, part in enumerate(s.split("`")):
        for a, b in (("\\", r"\textbackslash "), ("{", r"\{"), ("}", r"\}"), ("_", r"\_"), ("%", r"\%"), ("&", r"\&"), ("#", r"\#"),
                     ("^", r"\^{}"), ("~", r"\textasciitilde "), ("←", r"$\leftarrow$"), ("−", r"$-$"), ("→", r"$\rightarrow$")):
            part = part.replace(a, b)
        out.append(r"\texttt{" + part + "}" if i % 2 else part)
    return "".join(out)


def arch(name):
    text = (ROOT / "docs/submission/architecture.md").read_text()
    body = re.search(rf"<!-- arch-table:{name}:begin -->\n(.*?)<!-- arch-table:{name}:end -->", text, re.S).group(1)
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in body.strip().splitlines()[2:]]


def table(cols, heads, rows):
    head = r"\hd " + " & ".join(rf"\hc{{{h}}}" for h in heads) + r"\\"
    lines = [r"\noindent\makebox[\textwidth][c]{%", rf"\begin{{tabular}}{{{cols}}}", head]
    for i, r in enumerate(rows):
        lines.append((r"\rowcolor{zebra} " if i % 2 else "") + " & ".join(r) + r"\\")
    return "\n".join(lines + [r"\bottomrule", r"\end{tabular}}\par\medskip", ""])


def clean(s):
    return re.sub(r"DR 00\d\d: ?", "", s)


def words(image):
    return int(re.search(r"^WORDS (\d+)", (ROOT / f"firmware/build/{image}.cycles.txt").read_text(), re.M).group(1))


def tables():
    small = r"\footnotesize" + "\n"
    ins = [[tex(c) for c in (r[0], r[3], r[4], r[5], r[6].replace("unchanged", "·"), r[7].replace("unchanged", "·"), r[8])] for r in arch("opcodes")]
    ins = [[c.replace("control table", "see Table 3") for c in r] for r in ins]
    controls = arch("control")
    ctl = [[tex(clean(c)) for c in r] for r in controls]
    lib = []
    for proto, role, images, rate in LIBRARY:
        n = [words(i) for i in images.split()]
        lib.append([tex(proto), role, r"\raggedright " + ", ".join(tex(f"`{i}`") for i in images.split()), str(n[0]) if min(n) == max(n) else f"{min(n)}--{max(n)}", tex(rate)])
    kinds = {"power_in": "Power", "input": "Input", "output": "Output", "bidirectional": "I/O", "no_connect": "Empty"}
    cm = {}
    for c in csv.DictReader((HERE / "module_contacts.csv").open()):
        cm[int(c["contact"])] = (c["signal"], "Ground" if c["signal"] == "GND" else kinds[c["type"]])
    draw, small_draw = [], []
    for n, (name, kind) in cm.items():
        left = n <= 20
        y = round(10.226 - 0.508 * (n - 1 if left else 40 - n), 3)
        ys = round(7.821 - 0.381 * (n - 1 if left else 40 - n), 3)
        if kind == "Empty":
            small_draw.append(rf"\node[anchor=west,inner sep=0,text=muted] at (5.6,{ys}) {{{n}}};\node[anchor=west,inner sep=0] at (6.05,{ys}) {{KEY (empty)}};")
            draw.append(rf"\node[anchor=west,inner sep=0,text=muted] at (5.42,{y}) {{{n}}};\node[anchor=west,inner sep=0] at (5.92,{y}) {{KEY (empty)}};")
            continue
        colour = {"Power": "orange", "Ground": "muted"}.get(kind, "teal")
        x, side = (0, "left") if left else (5.2, "right")
        draw.append(rf"\contact{{{x}}}{{{y}}}{{{side}}}{{{n}}}{{{tex(name)}}}{{{colour}}}")
        small_draw.append(rf"\half{{{0 if left else 5.4}}}{{{ys}}}{{{n}}}{{{tex(name)}}}{{{colour}}}")
    rows = [[v for m in (n, n + 20) for v in (str(m), tex("`" + cm[m][0] + "`"), cm[m][1])] for n in range(1, 21)]
    ragged = r">{\raggedright\arraybackslash}"
    # The map no longer fits a single page. Keep the core and engine
    # registers together, then repeat the column labels for the extension.
    def control_table(rows):
        return table(rf"@{{}}lllll{ragged}p{{0.45in}}{ragged}p{{3.55in}}@{{}}",
                     ["Index", "Name", "W", "R", "W cyc", "R cyc", "Function"], rows)

    split = next(i for i, row in enumerate(controls) if row[0] == "`0x20`")
    return {
        "opcodes": small + r"\setlength{\tabcolsep}{3.5pt}" + "\n" + table(rf"@{{}}l{ragged}p{{1.45in}}l{ragged}p{{0.72in}}ll{ragged}p{{1.92in}}@{{}}", ["Mnemonic", "Operands", "Encoding", "Cycles", "Z", "C", "Effect"], ins),
        "control": small + control_table(ctl[:split]) + r"\tabletitle{Table 3 (continued). Memory, capture and timers}" + "\n" + control_table(ctl[split:]),
        "tht-drawing": "\n".join(draw) + "\n",
        "smt-drawing": "\n".join(small_draw) + "\n",
        "module-contacts": small + table("@{}rll@{\\hspace{0.8in}}rll@{}", ["Contact", "Name", "Type"] * 2, rows),
        "library": small + table(rf"@{{}}l{ragged}p{{0.85in}}p{{2.45in}}l{ragged}p{{1.45in}}@{{}}", ["Protocol", "Role", "Program", "Words", "Rate at 50 MHz"], lib),
    }


def layout(pdf):
    """Return (errors, short pages): captions or headings cut off from their content, and pages under 60% full."""
    html = subprocess.run(["pdftotext", "-bbox-layout", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    errors, short = [], []
    pages = re.findall(r'<page width="[\d.]+" height="([\d.]+)">(.*?)</page>', html, re.S)
    for n, (height, body) in enumerate(pages, 1):
        height, lines = float(height), []
        for y0, y1, words_ in re.findall(r'<line xMin="[\d.]+" yMin="([\d.]+)" xMax="[\d.]+" yMax="([\d.]+)">(.*?)</line>', body, re.S):
            if (n == 1 or float(y0) > 0.075 * height) and float(y1) < 0.945 * height:
                lines.append((float(y0), float(y1), " ".join(re.findall(r">([^<]+)</word>", words_))))
        if not lines:
            errors.append(f"page {n} is empty")
            continue
        first, last = min(lines)[2], max(lines, key=lambda x: x[1])
        if re.match(r"Figure \d+\.", first):
            errors.append(f"page {n} starts with the caption '{first}'")
        if re.match(r"(Table \d+\.|\d+(\.\d+)* [A-Z])", last[2]):
            errors.append(f"page {n} ends with the heading '{last[2]}'")
        full = (last[1] / height - 0.075) / 0.87
        if n < len(pages) and full < 0.6:
            short.append(f"page {n} is {full:.0%} full")
    return errors, short


def main(argv):
    gen, bad = HERE / "gen", []
    for name, text in tables().items():
        f, text = gen / f"{name}.tex", "% generated by docs/product/build.py; do not edit\n" + text
        if "--check" in argv:
            if not f.exists() or f.read_text() != text:
                bad.append(str(f.relative_to(ROOT)))
        else:
            gen.mkdir(exist_ok=True)
            f.write_text(text)
    if "--check" in argv:
        print("FAIL: run docs/product/build.py; stale: " + ", ".join(bad) if bad else "PASS: product tables match their sources")
        return bool(bad)
    failed = False
    if "--tables" not in argv:
        for doc in DOCS:
            with tempfile.TemporaryDirectory() as tmp:
                for _ in range(3):
                    r = subprocess.run(["xelatex", "-interaction=nonstopmode", "-halt-on-error", f"-output-directory={tmp}", f"{doc}.tex"], cwd=HERE, capture_output=True, text=True)
                if r.returncode:
                    print(r.stdout[-3000:])
                    return 1
                over = re.findall(r"Overfull \\hbox \((\d+\.\d+)pt[^\n]*lines? ([\d-]+)", r.stdout)
                (HERE / f"{doc}.pdf").write_bytes((Path(tmp) / f"{doc}.pdf").read_bytes())
                print(doc, re.search(r"\((\d+) pages?", r.stdout.replace("\n", "")).group(1), "pages;", "overfull:", [o for o in over if float(o[0]) > 3])
                errors, short = layout(HERE / f"{doc}.pdf")
                print("  layout:", "; ".join(errors + short) or "ok")
                failed = failed or bool(errors)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
