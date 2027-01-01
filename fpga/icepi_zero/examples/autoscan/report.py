"""Rebuild the contest scanner report from the two verified board recordings.

No live ports, programmer or precomputed answers are used. The browser can
display complete and partial decisions without implementing its own decoder.
"""
from datetime import datetime, timedelta
import json

from . import (audio_id, bench, decisions, detect, extra, native, observe,
               payloads, pulse, ring_tx, sent_rx, structure, trial, tty_id, video_tx)
from .common import Wave
from .sources import ROOT, inventory
from lab import image  # noqa: E402

SAMPLES = ROOT / "site/sample"
# No complete transaction is visible in these six observations.
UNKNOWN = {"biss_c.timeout", "teds.absent", "microlan.absent", "ibutton.absent", "quiet", "glitch"}
CODES = set("""
    irig_a irig_b ltc disk_ii c1541 mfm fm morse american_morse ita2 rtty
    bell103 bell202 caller_id kansas bbc_tape spectrum datasette wwvb dcf77
    msf pocsag ax25 rotary card paper track2 aiken ascii110 left16 i2s24
    cga ega vga gps wind ais sirc trinary
""".split())

# In the case selector, show what was connected. In the answer panel,
# show only the more general wire family where the waveform is ambiguous.
TITLES = {
    "uart": "UART", "can_2a": "CAN 2.0A", "i2c": "I²C", "midi": "MIDI",
    "dmx512": "DMX512", "ws2812": "WS2812", "i2s": "I²S", "modbus_rtu": "Modbus RTU",
    "ps2": "PS/2", "spi": "SPI", "onewire": "1-Wire", "dali": "DALI",
    "swd": "Serial Wire Debug", "nec_ir": "NEC infrared", "jtag": "JTAG",
    "usb_ls": "USB low speed", "usb_fs": "USB full speed", "eth_10bt": "10BASE-T Ethernet",
    "quiet": "Quiet wires", "glitch": "Single-clock glitch", "i2s16": "I²S · 16-bit samples",
    "i2s24": "I²S · 24-bit samples", "left16": "Left-justified audio · 16-bit samples",
    "dcc": "Model railway DCC", "cec": "HDMI-CEC", "ascii110": "ASCII · 110 baud",
    "cga": "CGA sync", "ega": "EGA sync", "vga": "VGA sync", "token": "Token Ring · free token",
    "gps": "GPS · NMEA RMC", "wind": "Wind · NMEA MWV", "ais": "AIS · AIVDM",
    "sirc": "Sony SIRC infrared", "trinary": "Nine-trit remote control",
    "contact_bank": "Parallel contacts", "overlap": "Overlapping pulses",
    "pulses": "Pulse stream", "quadrature_mouse": "Two-axis quadrature",
    "time_code": "Radio time code", "audio_slots": "Synchronous audio slots",
}
VARIANTS = {
    "fast": "faster clock", "slow": "slower clock", "missing": "missing response",
    "latency": "delayed response", "timeout": "timeout", "absent": "no device",
    "bad_data": "bad data CRC", "bad_r1": "bad R1 CRC", "alternate": "alternate reply",
    "stall": "backpressure", "inch": "inches", "no_ack": "no ACK", "eoi": "end of information",
    "release": "key release", "bad_parity": "bad parity", "compose_hold": "Compose held",
    "busy": "busy printer", "track18": "track 18", "track25": "track 25", "track31": "track 31",
    "corrupt": "corrupt check bits", "crc": "bad CRC", "native": "native transmitter",
}


def _packets(kind, run):
    if kind == "poly":
        yield run["raw"]
    elif kind in ("native", "chip"):
        yield from run["pages"].values()
    else:
        for parts in run["pages"].values():
            yield from parts


def _metadata(recordings):
    """Bind every run to its unit and to the image used for the library.

    Unit labels are operator supplied. The UTC fields have whole-second
    resolution and may match across units running concurrently.
    """
    if set(recordings) != {"A", "B"}:
        raise ValueError("expected both units A and B")
    library = json.loads((SAMPLES / "icepi.json").read_text())
    replay = [r for r in library["runs"] if r["fixture"] == "replay"]
    if (len(replay) != 2 or {r["unit"] for r in replay} != set(recordings)
            or len({r["bitstream"] for r in replay}) != 1):
        raise ValueError("no common FPGA image for the library")
    bitstream = replay[0]["bitstream"]
    common = {"unit", "bitstream", "start", "finish"}
    sections = {
        "scan": {"clock", "schema", "pages", "image"}, "native": {"clock", "pages", "images"},
        "chip": {"pages", "images"}, "frame": {"pages", "image"},
        "extra": {"pages", "images"}, "poly": {"raw", "images"},
    }
    for unit, runs in recordings.items():
        if runs.keys() != sections.keys():
            raise ValueError(f"incorrect run set on {unit}")
        for key, fields in sections.items():
            run = runs[key]
            if (set(run) != common | fields or run["unit"] != unit or run["bitstream"] != bitstream
                    or "clock" in fields and run["clock"] != observe.CLOCK):
                raise ValueError(f"wrong metadata for {unit}/{key}")
            if "schema" in fields and (type(run["schema"]) is not int or run["schema"] != observe.VERSION):
                raise ValueError(f"invalid sampler schema on {unit}")
            start, finish = (datetime.fromisoformat(run[name]) for name in ("start", "finish"))
            if start.utcoffset() != timedelta(0) or finish.utcoffset() != timedelta(0) or start > finish:
                raise ValueError(f"invalid UTC interval for {unit}/{key}")
            for packet in _packets(key, run):
                if (set(packet) != {"first", "last", "stage", "run", "pages", "stimulus_reply", "stimulus_sha256"}
                        or type(packet["first"]) is not int or type(packet["last"]) is not int):
                    raise ValueError(f"unexpected packet metadata for {unit}/{key}")


def _read(runs):
    """Regrade raw board replies. These routines also verify program hashes."""
    main = dict(observe.verify(runs["scan"]))
    tx = native.verify(runs["native"])
    if main.keys() & tx.keys() != {"sent"}:
        raise ValueError("unexpected overlapping scanner and transmitter labels")
    chip = decisions.verify({**main, **tx}, runs["chip"])
    additional, columns = extra.run(runs["extra"])
    if additional.keys() & (main.keys() | tx.keys()):
        raise ValueError("duplicate follow-up label")
    # These totals cover the original sampler run alone.
    sampled = dict(pages=sum(len(pages) for pages in runs["scan"]["pages"].values()),
                   changes=sum(len(w.events)-1 for w in main.values()))
    native_waves = {("sent.native" if k == "sent" else k): w for k, w in tx.items()}
    direct = native_waves.keys() | video_tx.PINS.keys() | ring_tx.PINS.keys()
    waves = {**main, **native_waves, **additional}
    if (len(main), len(tx), len(additional), len(waves)) != (170, 7, 9, 186):
        raise ValueError("incomplete waveform inventory")
    results = dict(chip=chip, columns=columns, payloads=payloads.process(runs["frame"]),
                   pulses=pulse.process(runs["poly"]), sampled=sampled)
    return waves, direct, results


def _verify(recordings):
    if not __debug__:
        raise RuntimeError("enable assertions for capture verification")
    _metadata(recordings)
    verified = {}
    for unit, runs in recordings.items():
        try:
            verified[unit] = _read(runs)
        except (AssertionError, KeyError, ValueError, IndexError) as error:
            raise ValueError(f"invalid raw data from unit {unit}") from error
    if verified["A"] != verified["B"]:
        raise ValueError("decoded observations or instrument results differ across boards")
    # Include pins outside the selected wire subset in the comparison.
    for key, a in recordings["A"].items():
        field = "raw" if key == "poly" else "pages"
        if a[field] != recordings["B"][key][field]:
            raise ValueError(f"raw replies differ across boards for {key}")
    return verified["A"]


def _images():
    programs = {key: words for source in (native.senders, video_tx.programs, ring_tx.programs)
                for key, words, _, _ in source()}
    programs.update(i2s_rx=native.stock("i2s_rx"), audio_id=audio_id.program()[0],
                    tty_id=tty_id.program()[0], sent_rx=sent_rx.program()[0], sampler=observe.PROGRAM)
    programs.update({f"engine{i}": words for i, words in pulse.banks().items()})
    return {key: image(words) for key, words in programs.items()}


def _step(wave, eighth):
    # Prefixes count changes, excluding the idle-level observation at tick 0.
    count = (len(wave.events)-1)*eighth//8
    prefix = Wave(wave.n, wave.events[:count+1])
    return dict(count=count, answers=detect.identify(prefix), timing=structure.test(prefix))


def _row(key, wave, direct, names):
    base, _, variant = key.partition(".")
    name = names[base] + (" · " + VARIANTS[variant] if variant else "")
    if key in UNKNOWN:
        group = "Control"
    elif base in bench.PINS:
        group = "Measurement"
    elif base in CODES:
        group = "Code / format"
    else:
        group = "Wire protocol"
    steps = [_step(wave, i) for i in range(1, 9)]
    profile = "i2s" if base == "i2s16" else detect.ALIASES.get(base, base)
    expected = [] if key in UNKNOWN else [profile]
    actual = list(steps[-1]["answers"])
    if actual != expected:
        raise ValueError(f"{key} expected {expected}, got {actual}")
    for step in steps:
        if missing := step["answers"].keys()-names.keys():
            raise ValueError(f"unlabeled profiles {missing}")
    return dict(key=key, name=name, group=group, mode="native" if key in direct else "sampler",
                n=wave.n, events=wave.events, steps=steps)


def build():
    """Return JSON-ready measurements, program images and a fresh host trial."""
    waves, direct, results = _verify(json.loads((SAMPLES / "autoscan.json").read_text()))
    programs, _ = inventory()
    names = {key: example.name for key, example in programs.items()}
    names.update(TITLES)
    rows = [_row(k, w, direct, names) for k, w in waves.items()]
    return dict(rows=rows, names=names, images=_images(), stats=trial.score(), **results)
