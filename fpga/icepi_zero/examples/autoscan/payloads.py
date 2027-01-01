"""Measure the difference between identifying a bus and identifying its payload."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from .sources import ROOT
from .observe import utc
from .common import project
from .detect import identify
from capture_examples import digest, take, unpack, stimulus
from engine import Case
from measurements import spi_monitor
from recognize import isolated
import asm

# Publish each byte then its complement. The pair provides a verifiable
# transfer event even when adjacent bytes are identical. UIO stays passive.
SOURCE = spi_monitor().replace("OUT UO_OUT, R1\nJMP restart",
                              "OUT UO_OUT, R1\nLDI R2, 255\nXOR R1, R2\nOUT UO_OUT, R1\nJMP restart")
PROGRAM = asm.assemble_text(SOURCE).words
BLOCK = 250


def payloads():
    yield "text", b"2AM LOGIC\r\n"
    # One sector of signed stereo test vectors. No sound is rendered.
    yield "samples", b"".join(pack(">hh", i-294, 293-i) for i in range(588))
    yield "image", (ROOT / "docs/product/img/owl.jpg").read_bytes()


def transfer(data):
    pins = {1: (0, 4), 65: (0, 0)}
    t = 100
    for value in data:
        for i in reversed(range(8)):
            line = value >> i & 1
            pins[t] = (0, 2*line)
            pins[t+50] = (0, 2*line+1)
            t += 100
    pins[t] = (0, 0)
    pins[t+40] = (0, 4)
    return Case(t+100, None, pins)


def recover(trace, count):
    if any(b or e for _, _, b, e in trace.events):
        raise ValueError("observer drove the bus")
    # Only one transfer per eight serial clocks. A firmware strobe
    # (the byte-to-complement transition) must occur in each slot.
    found = {}
    for t, inverted, *_ in trace.events[1:]:
        slot, offset = divmod(t-850, 800)
        if not 0 <= slot < count or not 0 <= offset < 42:
            raise ValueError("transfer between byte slots")
        if trace.at(t-3)[0] ^ inverted == 255 and trace.at(t-1)[0] == trace.at(t-3)[0]:
            found[slot] = inverted ^ 255
    if set(found) != set(range(count)):
        raise ValueError("missing byte strobes")
    return bytes(found[i] for i in range(count))


def describe(data):
    """Read the JFIF marker chain through the baseline frame and scan header."""
    if data[:4] == b"\xff\xd8\xff\xe0" and data[6:11] == b"JFIF\x00" and data[-2:] == b"\xff\xd9":
        i, frame = 2, None
        while i+4 <= len(data) and data[i] == 255:
            marker = data[i+1]
            length = int.from_bytes(data[i+2:i+4], "big")
            if length < 2 or i+2+length > len(data):
                break
            if marker == 192 and length >= 11:
                height = int.from_bytes(data[i+5:i+7], "big")
                width = int.from_bytes(data[i+7:i+9], "big")
                if width and height and data[i+4] == 8:
                    frame = f"JFIF · baseline JPEG · {width} × {height}"
            if marker == 218 and frame and i+2+length < len(data)-2:
                return frame
            i += 2+length
    if data and all(32 <= x <= 126 or x in (10, 13) for x in data):
        return "ASCII-compatible text"
    return "Unmarked binary data"


def process(report, ser=None):
    if not __debug__ or report["image"] != digest(PROGRAM):
        raise ValueError("verify the image and enable assertions")
    result = {}
    for key, data in payloads():
        pages = report["pages"].setdefault(key, []) if ser is not None else report["pages"][key]
        got = bytearray()
        for n, first in enumerate(range(0, len(data), BLOCK)):
            part = data[first:first+BLOCK]
            case = transfer(part)
            payload = stimulus(case, 0)
            if ser is not None:
                print(key, first, flush=True)
                pages.append(take(ser, PROGRAM, payload, 0, case.cycles))
            reply = pages[n]
            if reply["first"] or reply["last"] != case.cycles:
                raise ValueError("wrong capture length")
            trace = unpack(reply, PROGRAM, payload)
            read = recover(trace, len(part))
            if read != part:
                raise ValueError(f"byte mismatch {key} {first}")
            got.extend(read)
        if len(pages) != (len(data)+BLOCK-1)//BLOCK:
            raise ValueError("wrong page count")
        view = project("r0 r1 r2", [(0, 0, 0, 0)], transfer(got[:16]).inputs)
        if list(identify(view)) != ["spi"]:
            raise ValueError("the staged bus failed the SPI test")
        result[key] = dict(format=describe(got), data=b64encode(got).decode(), bytes=len(got),
                           packets=len(pages), sha256=sha256(got).hexdigest())
    if report["pages"].keys() != result.keys():
        raise ValueError("unexpected payload")
    return result


def capture(port, board, bitstream, target):
    if target.exists():
        raise FileExistsError(target)
    report = dict(start=utc(), unit=board, image=digest(PROGRAM), pages={},
                  bitstream=sha256(bitstream.read_bytes()).hexdigest())
    with isolated(port) as ser:
        process(report, ser)
    report["finish"] = utc()
    with target.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True)
    p.add_argument("--unit", choices=("A", "B"), required=True)
    p.add_argument("--bitstream", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    capture(args.port, args.unit, args.bitstream, args.out)
