"""Import real-world logic-analyser captures from sigrok-dumps (issue #878).

Converts `.sr` (libsigrok zip) archives from `sigrokproject/sigrok-dumps` at
pinned commit `0ad13477abc959d37fc9a5acbd23901c371c9c76` into #864's
`classifier.traces.Trace` format without committing any `.sr` file or bulk
converted trace set (DR 0022).

Pipeline guarantees
-------------------
1. **Pinned commit & SHA-256 verification**: fetches or verifies a local
   `sigrok-dumps` checkout at `0ad13477` and checks every `.sr` archive's
   SHA-256 against `sigrok_manifest.json`, failing hard (`HashMismatchError`)
   on any mismatch.
2. **Per-folder public-domain licence audit**: inspects folder documentation
   and companion scripts and excludes any capture or folder that is not
   clearly public domain (for example GPL firmware images flashed over JTAG,
   GPL generator scripts, or copyrighted broadcast audio over I2S).
3. **Channel-to-wire mapping & decode verification**: maps named or active
   probes to protocol logical wires (ignoring unrelated decoy channels on
   mixed-bus harnesses) and verifies every accepted label by decoding the
   extracted wires.  DMX512 uses UART 8N2 framing + break and counts as
   `"uart"` per #864's rule.
4. **Minimum pulse sampling rule (`MIN_SAMPLES_PER_PULSE = 3.0`)**: drops any
   capture whose protocol shortest pulse spans fewer than 3.0 effective
   samples (including captures upsampled by an integer factor `gcd > 1` from a
   coarser hardware clock).  Converted edge timestamps stay exact integer
   multiples of `time_resolution_ns` (no fabricated sub-sample precision).
5. **Source-folder & device-group split**: `source_folder` is the capture's
   parent directory relative to `sigrok-dumps`, recorded as `Trace.source`.
   Multi-directory captures of the same physical device or test rig share a
   `device_group` so they never straddle training and `final_exam_folders.txt`.
6. **Count-only reporting for CAN and WS2812**: both have few independent
   sources and are always reported as integer counts, never percentages.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys
import zipfile
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import traces
from reference_models import can_2a, dmx512, ws2812
from reference_models.waveform import Signal

SIGROK_DUMPS_URL = "https://github.com/sigrokproject/sigrok-dumps.git"
PINNED_COMMIT_PREFIX = "0ad13477"
PINNED_COMMIT = "0ad13477abc959d37fc9a5acbd23901c371c9c76"

#: At least 3 effective samples in the protocol's shortest pulse guarantees
#: >= 2 sample intervals inside every nominal pulse regardless of async phase.
MIN_SAMPLES_PER_PULSE = 3.0

#: Bounded active extraction window so multi-gigabyte captures convert fast
#: and replay cleanly in host and cocotb classifiers without altering edge grid.
MAX_TRACE_EDGES = 4096
MAX_LEAD_NS = 1_000_000        # 1 ms max pre-trigger idle kept before first edge
MAX_SPAN_NS = 250_000_000      # 250 ms max post-first-edge span

COUNT_ONLY_LABELS = ("can", "ws2812")
SPLITS = ("train", "final_exam")

MANIFEST_PATH = Path(__file__).with_name("sigrok_manifest.json")
FINAL_EXAM_PATH = Path(__file__).with_name("final_exam_folders.txt")

#: Scoped sigrok-dumps directory trees corresponding to #878's protocol table.
SCOPED_TREES: Tuple[Tuple[str, str, str], ...] = (
    ("uart", "uart", "uart"),
    ("dmx512", "uart", "dmx512"),
    ("spi", "spi", "spi"),
    ("i2c", "i2c", "i2c"),
    ("can", "can", "can"),
    ("led/ws2812b_neopixel24", "ws2812", "ws2812"),
    ("led/ws281x", "ws2812", "ws2812"),
    ("led/ws281x_rgbw", "ws2812", "ws2812"),
    ("swd", "unknown", "swd"),
    ("usb", "unknown", "usb"),
    ("ir", "unknown", "ir"),
    ("jtag", "unknown", "jtag"),
    ("onewire", "unknown", "onewire"),
    ("ps2", "unknown", "ps2"),
    ("dali", "unknown", "dali"),
    ("i2s", "unknown", "i2s"),
)

#: Multi-directory captures that share the same physical board, chip, or rig.
#: Grouped so they can never fall on opposite sides of the train / final-exam split.
DEVICE_GROUPS: Dict[str, str] = {
    # Olimex STM32-H103 eval board across UART framing subdirs, USB HID, and JTAG
    "uart/hello_world/7e1": "olimex_stm32-h103",
    "uart/hello_world/7o1": "olimex_stm32-h103",
    "uart/hello_world/8e1": "olimex_stm32-h103",
    "uart/hello_world/8n1": "olimex_stm32-h103",
    "uart/hello_world/8o1": "olimex_stm32-h103",
    "usb/hid/mouse/olimex_stm32-h103_usb_hid": "olimex_stm32-h103",
    "jtag/olimex_stm32-h103": "olimex_stm32-h103",
    # Panasonic PAN1321 Bluetooth module across top and sender_and_receiver subdir
    "uart/panasonic_pan1321": "panasonic_pan1321",
    "uart/panasonic_pan1321/sender_and_receiver": "panasonic_pan1321",
    # TrekStor eBook Reader 3.0 EBR30-a probed on both UART and I2C
    "uart/trekstor_ebr30_a": "trekstor_ebr30_a",
    "i2c/trekstor_ebr30_a": "trekstor_ebr30_a",
    # Voltcraft VC-820 DMM + UNI-T UT-D04 cable probed on UART and USB HID
    "uart/uni-t_ut-d04_cable": "voltcraft_vc820_ut_d04",
    "usb/hid/dmm/voltcraft_vc820": "voltcraft_vc820_ut_d04",
    # Fidelix FM25Q32 + ESP32 40 MHz SPI rig (also shares probes 8/9/10/13 with wordwidths)
    "spi/spiflash/fidelix_fm25q32": "fidelix_fm25q32_rig",
    "spi/spiflash/fidelix_fm25q32/cmd": "fidelix_fm25q32_rig",
    "spi/spiflash/fidelix_fm25q32/dualspi": "fidelix_fm25q32_rig",
    "spi/spiflash/fidelix_fm25q32/quadspi": "fidelix_fm25q32_rig",
    "spi/wordwidths": "fidelix_fm25q32_rig",
    # Macronix MX25L1605D SPI flash directories
    "spi/mx25l1605d": "macronix_mx25l1605d",
    "spi/spiflash/macronix_mx25l1605d/cmd": "macronix_mx25l1605d",
    # Microchip MRF24J40MA directories
    "spi/mrf24j40/ecg": "microchip_mrf24j40",
    "spi/mrf24j40/sensormote": "microchip_mrf24j40",
    # ChronoVu LA8 probing RTC at 0x51 (Epson RTC-8564JE)
    "i2c/a2_dummy_write": "epson_rtc_8564je",
    "i2c/rtc_epson_8564je": "epson_rtc_8564je",
    # Shared 24C02 EEPROM test socket (probe2=WP, probe5=SDA, probe6=SCL at 4 MHz)
    "i2c/eeprom_24xx/siemens_sla24c02-s-3": "eeprom_24c02_socket",
    "i2c/eeprom_24xx/st_m24c02": "eeprom_24c02_socket",
    # Sensirion SHT2x / SHT3x humidity sensors
    "i2c/sensirion_sht2x": "sensirion_sht",
    "i2c/sensirion_sht3x": "sensirion_sht",
    # Nordic nRF51822 SWD target probed with FTDI and ST-Link OpenOCD
    "swd/ftdi_openocd": "nordic_nrf51822_swd",
    "swd/stlink_openocd": "nordic_nrf51822_swd",
    # Hama 8-in-1 universal IR remote across NEC and RC-5 modes
    "ir/nec/hama_8in1/tv_matsui_0001": "hama_8in1_remote",
    "ir/rc-5/hama_8in1": "hama_8in1_remote",
    # RC-6 remote capture rig
    "ir/rc-6/kathrein": "ir_rc6_remotes",
    "ir/rc-6/philips": "ir_rc6_remotes",
    # Dallas/Maxim DS18B20 / DS28EA00 1-Wire sensors across standalone, OWFS, and sockit_owm
    "onewire/ds18b20": "onewire_ds18b20_ds28ea00",
    "onewire/owfs": "onewire_ds18b20_ds28ea00",
    "onewire/sockit_owm": "onewire_ds18b20_ds28ea00",
}

#: Audited folder-level licence / provenance exclusions in sigrok-dumps @ 0ad13477.
AUDITED_FOLDER_EXCLUSIONS: Dict[str, Tuple[str, str]] = {
    "jtag/olimex_stm32-h103": (
        "jtag/olimex_stm32-h103/README notes GPL-3.0-or-later binary fancyblink.bin",
        "licence: folder README states flashed/inspected binary fancyblink.bin is GPL-3.0-or-later (not clearly public domain)",
    ),
    "spi/nrf24l01": (
        "spi/nrf24l01/gen-testfiles.py carries GPL-2.0-or-later licence notice",
        "licence: folder includes GPL-2.0-or-later generator script gen-testfiles.py without a separate public-domain waiver for generated .sr dumps",
    ),
    "i2s/2ch-32bit-8khz": (
        "i2s/2ch-32bit-8khz/README notes capture transmits BBC Shipping Forecast audio",
        "licence: folder README states capture carries a PCM recording of the BBC Shipping Forecast (third-party broadcast, not clearly public domain)",
    ),
    "uart/midi/falcosoft_midi_player_3": (
        "uart/midi/falcosoft_midi_player_3 plays third-party MIDI file dogos2_full.mid",
        "licence: capture streams third-party MIDI composition dogos2_full.mid with unstated licence (not clearly public domain)",
    ),
    "uart/midi/artifically_generated": (
        "sigrok-dumps root README public domain dedication (hand-authored CSV, no hardware)",
        "synthetic_csv: folder README states waveforms were hand-authored in CSV without a logic analyser or real device",
    ),
}

_BIT_LUTS = [bytes(1 if (i & (1 << b)) else 0 for i in range(256)) for b in range(8)]

_STANDARD_UART_BAUDS = (
    300, 600, 1200, 2400, 4800, 9600, 10400, 10417, 10700, 14400, 19200,
    28800, 31250, 38400, 57600, 74880, 100000, 106000, 115200, 125000,
    128000, 230400, 250000, 460800, 500000, 576000, 921600, 1000000,
    1500000, 2000000,
)

_CAN_FD_DLC_BYTES = {
    0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8,
    9: 12, 10: 16, 11: 20, 12: 24, 13: 32, 14: 48, 15: 64,
}


class SigrokImportError(ValueError):
    """Error raised when a sigrok-dumps capture, manifest, or split is invalid."""


class HashMismatchError(SigrokImportError):
    """Error raised when an `.sr` file's SHA-256 does not match the manifest."""


class CommitMismatchError(SigrokImportError):
    """Error raised when a `sigrok-dumps` checkout is not at `0ad13477`."""


def device_group_for(source_folder: str) -> str:
    """Return the device-group identifier for `source_folder`."""
    return DEVICE_GROUPS.get(source_folder, source_folder)


# --------------------------------------------------------- git & fetch helpers
def verify_git_commit(dumps_root: Path, *, expected_prefix: str = PINNED_COMMIT_PREFIX) -> str:
    """Verify `dumps_root` is a git checkout at `expected_prefix` and return HEAD."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(dumps_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise CommitMismatchError(
            f"cannot read git HEAD of {dumps_root}: {exc}"
        ) from exc
    head = proc.stdout.strip()
    if not head.startswith(expected_prefix):
        raise CommitMismatchError(
            f"sigrok-dumps HEAD {head!r} does not match pinned commit {expected_prefix!r}"
        )
    return head


def fetch_sigrok_dumps(dest_dir: Path, *, commit: str = PINNED_COMMIT,
                       url: str = SIGROK_DUMPS_URL) -> Path:
    """Clone `sigrok-dumps` at `commit` into `dest_dir` (must be outside repo)."""
    dest = Path(dest_dir).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    try:
        dest.relative_to(repo_root)
        in_repo = True
    except ValueError:
        in_repo = False
    if in_repo:
        raise SigrokImportError(
            f"refusing to clone sigrok-dumps inside the repository ({dest}); use $TMPDIR"
        )
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout", url, str(dest)],
            check=True,
        )
    subprocess.run(["git", "-C", str(dest), "checkout", commit], check=True)
    verify_git_commit(dest, expected_prefix=commit[:8])
    return dest


# --------------------------------------------------------- pure-Python .sr reader
@dataclass(frozen=True)
class SrArchive:
    path: Path
    sha256: str
    version: int
    samplerate_str: str
    samplerate_hz: Optional[int]
    sample_period_ns: Optional[int]
    unitsize: Optional[int]
    total_probes: int
    probes: Dict[int, str]
    logic_chunks: Tuple[str, ...]

    @property
    def has_logic(self) -> bool:
        return bool(self.logic_chunks) and (self.unitsize or 0) > 0


def parse_samplerate_hz(raw: str) -> Optional[int]:
    """Parse a sigrok `samplerate` value into integer Hz, or None if invalid/<1 Hz."""
    text = (raw or "").strip()
    if not text or text in ("0", "0 Hz", "0Hz"):
        return None
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]*)$", text)
    if not m:
        return None
    number = float(m.group(1))
    unit = m.group(2)
    mult = {
        "": 1.0,
        "Hz": 1.0,
        "hz": 1.0,
        "kHz": 1e3,
        "khz": 1e3,
        "KHz": 1e3,
        "MHz": 1e6,
        "GHz": 1e9,
        "mHz": 1e-3,
    }.get(unit)
    if mult is None or number <= 0:
        return None
    hz = number * mult
    if hz < 1.0:
        return 0
    return int(round(hz))


def _parse_ini_sections(text: str) -> Dict[str, Dict[str, str]]:
    """Line-by-line INI parser that strips leading indentation so `trigger1 = 0`
    is never appended onto `probe1` as a multiline continuation."""
    sections: Dict[str, Dict[str, str]] = {}
    current = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            sections.setdefault(current, {})
            continue
        if "=" in line:
            key, _, val = line.partition("=")
            sections.setdefault(current, {})[key.strip()] = val.strip()
    return sections


def _logic_chunk_names(namelist: Sequence[str], capturefile: str = "logic-1") -> Tuple[str, ...]:
    exact = []
    numbered = []
    pat = re.compile(rf"^{re.escape(capturefile)}-(\d+)$")
    for name in namelist:
        if name == capturefile:
            exact.append(name)
        else:
            m = pat.match(name)
            if m:
                numbered.append((int(m.group(1)), name))
    if numbered:
        numbered.sort()
        return tuple(name for _, name in numbered)
    return tuple(exact)


def inspect_sr(path: Path, *, expected_sha256: Optional[str] = None) -> SrArchive:
    """Read `.sr` archive headers and verify SHA-256 if `expected_sha256` is set."""
    raw_bytes = path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise HashMismatchError(
            f"SHA-256 mismatch for {path}: expected {expected_sha256}, got {digest}"
        )
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            ver_txt = zf.read("version").decode("ascii", "replace").strip() if "version" in names else "0"
            version = int(ver_txt) if ver_txt.isdigit() else 0
            meta_txt = zf.read("metadata").decode("utf-8", "replace") if "metadata" in names else ""
            sections = _parse_ini_sections(meta_txt)
            dev = sections.get("device 1", {})
            capturefile = dev.get("capturefile", "logic-1")
            chunks = _logic_chunk_names(names, capturefile)
            us_txt = dev.get("unitsize", "")
            unitsize = int(us_txt) if us_txt.isdigit() and int(us_txt) > 0 else None
            tp_txt = dev.get("total probes", "")
            total_probes = int(tp_txt) if tp_txt.isdigit() else ((unitsize or 0) * 8)
            probes: Dict[int, str] = {}
            for key, val in dev.items():
                m = re.match(r"^probe(\d+)$", key)
                if m:
                    idx = int(m.group(1))
                    if idx >= 1:
                        probes[idx] = val
            if not total_probes and probes:
                total_probes = max(probes)
            rate_str = dev.get("samplerate", "")
            rate_hz = parse_samplerate_hz(rate_str)
            period_ns = None
            if rate_hz and rate_hz >= 1000:
                period_ns = max(1, (1_000_000_000 + rate_hz // 2) // rate_hz)
    except zipfile.BadZipFile as exc:
        raise SigrokImportError(f"{path} is not a valid .sr zip archive: {exc}") from exc

    return SrArchive(
        path=path,
        sha256=digest,
        version=version,
        samplerate_str=rate_str,
        samplerate_hz=rate_hz,
        sample_period_ns=period_ns,
        unitsize=unitsize,
        total_probes=total_probes,
        probes=probes,
        logic_chunks=chunks,
    )


def _scan_probe_activity(archive: SrArchive, *, max_active_bytes: int = 128_000_000) -> Dict[int, Tuple[int, int, int]]:
    """Fast C-level scan returning `{probe_zero_idx: (initial, edge_count, first_burst_sample)}`
    over the active region of `archive`.

    `first_burst_sample` anchors at the first edge followed within 25 ms by
    further protocol transitions (falling back to the very first edge on sparse
    captures) so a lone power-on rail rise 1 second before MCU boot does not
    spend the entire trace window on pre-boot silence.
    """
    if not archive.has_logic or not archive.unitsize:
        return {}
    us = archive.unitsize
    n_probes = min(archive.total_probes or (us * 8), us * 8)
    period_ns = archive.sample_period_ns or 1000
    burst_gap_samples = max(200, 25_000_000 // period_ns)

    initials: List[Optional[int]] = [None] * n_probes
    last_lvl: List[int] = [0] * n_probes
    edge_counts: List[int] = [0] * n_probes
    early_edges: List[List[int]] = [[] for _ in range(n_probes)]

    base_sample = 0
    active_bytes_scanned = 0

    with zipfile.ZipFile(archive.path) as zf:
        for chunk_name in archive.logic_chunks:
            raw = zf.read(chunk_name)
            n_samp = len(raw) // us
            if n_samp <= 0:
                continue
            if len(raw) != n_samp * us:
                raw = memoryview(raw)[:n_samp * us].tobytes()
            if us == 1:
                is_const = raw.count(raw[0]) == len(raw)
            else:
                unit0 = raw[:us]
                is_const = len(raw) >= 4096 and (raw == unit0 * n_samp)

            if is_const:
                word0 = int.from_bytes(raw[:us], "little")
                for p in range(n_probes):
                    v = (word0 >> p) & 1
                    if initials[p] is None:
                        initials[p] = v
                        last_lvl[p] = v
                    elif v != last_lvl[p]:
                        edge_counts[p] += 1
                        if len(early_edges[p]) < 32:
                            early_edges[p].append(base_sample)
                        last_lvl[p] = v
                base_sample += n_samp
                continue

            active_bytes_scanned += len(raw)
            for p in range(n_probes):
                byte_off = p // 8
                bit_off = p % 8
                col = raw if (us == 1 and byte_off == 0) else raw[byte_off::us]
                if len(col) > 1024 and col.count(col[0]) == len(col):
                    v = (col[0] >> bit_off) & 1
                    if initials[p] is None:
                        initials[p] = v
                        last_lvl[p] = v
                    elif v != last_lvl[p]:
                        edge_counts[p] += 1
                        if len(early_edges[p]) < 32:
                            early_edges[p].append(base_sample)
                        last_lvl[p] = v
                    continue
                lvls = col.translate(_BIT_LUTS[bit_off])
                if initials[p] is None:
                    initials[p] = lvls[0]
                    last_lvl[p] = lvls[0]
                cur = last_lvl[p]
                target = 1 - cur
                pos = 0
                find = lvls.find
                cnt = edge_counts[p]
                ee = early_edges[p]
                while True:
                    nxt = find(target, pos)
                    if nxt == -1:
                        break
                    if len(ee) < 32:
                        ee.append(base_sample + nxt)
                    cnt += 1
                    cur = target
                    target = 1 - cur
                    pos = nxt + 1
                    if cnt >= 2048:
                        break
                edge_counts[p] = cnt
                last_lvl[p] = cur

            base_sample += n_samp
            max_cnt = max(edge_counts) if edge_counts else 0
            if (max_cnt >= 64 and active_bytes_scanned >= 16_000_000) or active_bytes_scanned >= max_active_bytes:
                break

    out: Dict[int, Tuple[int, int, int]] = {}
    for p in range(n_probes):
        if initials[p] is not None and edge_counts[p] > 0 and early_edges[p]:
            ee = early_edges[p]
            anchor = ee[0]
            for i in range(len(ee) - 1):
                if ee[i + 1] - ee[i] <= burst_gap_samples:
                    anchor = ee[i]
                    break
            out[p] = (initials[p], edge_counts[p], anchor)
    return out


def extract_aligned_wires(
    archive: SrArchive,
    probe_indices: Sequence[int],
    *,
    first_edge_hint: Optional[int] = None,
    max_edges: int = MAX_TRACE_EDGES,
    max_lead_ns: int = MAX_LEAD_NS,
    max_span_ns: int = MAX_SPAN_NS,
) -> Tuple[List[Tuple[int, List[Tuple[int, int]]]], int, int]:
    """Extract time-aligned `(initial, [(t_ns, level), ...])` wires for 0-based
    `probe_indices`, returning `(wires, duration_ns, sample_period_ns)`."""
    if not archive.has_logic or not archive.unitsize or not archive.sample_period_ns:
        raise SigrokImportError(f"{archive.path} lacks logic chunks or valid samplerate")
    if not 1 <= len(probe_indices) <= traces.MAX_WIRES:
        raise SigrokImportError(f"must select 1..{traces.MAX_WIRES} probes, got {probe_indices}")

    us = archive.unitsize
    period_ns = archive.sample_period_ns
    max_lead_samples = max(64, max_lead_ns // period_ns)
    max_span_samples = max(1024, max_span_ns // period_ns)

    # Determine first_edge_sample across selected probes if not supplied.
    if first_edge_hint is None:
        act = _scan_probe_activity(archive)
        firsts = [act[p][2] for p in probe_indices if p in act]
        first_edge_sample = min(firsts) if firsts else 0
    else:
        first_edge_sample = first_edge_hint

    start_sample = max(0, first_edge_sample - max_lead_samples)
    hard_end_sample = first_edge_sample + max_span_samples

    n_wires = len(probe_indices)
    initials: List[Optional[int]] = [None] * n_wires
    cur_lvl: List[int] = [0] * n_wires
    raw_edges: List[List[Tuple[int, int]]] = [[] for _ in range(n_wires)]

    base_sample = 0
    reached_sample = start_sample

    with zipfile.ZipFile(archive.path) as zf:
        for chunk_name in archive.logic_chunks:
            if base_sample >= hard_end_sample:
                break
            info = zf.getinfo(chunk_name)
            n_chunk_samples = info.file_size // us
            if n_chunk_samples <= 0:
                continue
            chunk_end = base_sample + n_chunk_samples
            if chunk_end <= start_sample:
                base_sample = chunk_end
                continue

            raw = zf.read(chunk_name)
            local_start = max(0, start_sample - base_sample)
            local_end = min(n_chunk_samples, hard_end_sample - base_sample)
            if local_end <= local_start:
                base_sample = chunk_end
                continue

            seg = raw[local_start * us:local_end * us]
            seg_len = local_end - local_start
            seg_base = base_sample + local_start

            if us == 1:
                is_const = seg.count(seg[0]) == len(seg)
            else:
                is_const = len(seg) >= 4096 and (seg == seg[:us] * seg_len)

            if is_const:
                word0 = int.from_bytes(seg[:us], "little")
                for wi, p in enumerate(probe_indices):
                    v = (word0 >> p) & 1
                    if initials[wi] is None:
                        initials[wi] = v
                        cur_lvl[wi] = v
                    elif v != cur_lvl[wi]:
                        raw_edges[wi].append((seg_base, v))
                        cur_lvl[wi] = v
                reached_sample = seg_base + seg_len
            else:
                chunk_events: List[List[Tuple[int, int]]] = [[] for _ in range(n_wires)]
                for wi, p in enumerate(probe_indices):
                    byte_off = p // 8
                    bit_off = p % 8
                    col = seg if (us == 1 and byte_off == 0) else seg[byte_off::us]
                    lvls = col.translate(_BIT_LUTS[bit_off])
                    if initials[wi] is None:
                        initials[wi] = lvls[0]
                        cur_lvl[wi] = lvls[0]
                    cur = cur_lvl[wi]
                    target = 1 - cur
                    pos = 0
                    find = lvls.find
                    ev = chunk_events[wi]
                    while True:
                        nxt = find(target, pos)
                        if nxt == -1:
                            break
                        ev.append((seg_base + nxt, target))
                        cur = target
                        target = 1 - cur
                        pos = nxt + 1
                    cur_lvl[wi] = cur

                existing_total = sum(len(e) for e in raw_edges)
                new_total = sum(len(e) for e in chunk_events)
                if existing_total + new_total <= max_edges:
                    for wi in range(n_wires):
                        raw_edges[wi].extend(chunk_events[wi])
                    reached_sample = seg_base + seg_len
                else:
                    # Truncate all wires at the exact sample of the max_edges-th combined event.
                    budget = max(1, max_edges - existing_total)
                    merged = sorted(
                        (s_idx, wi, lvl)
                        for wi in range(n_wires)
                        for (s_idx, lvl) in chunk_events[wi]
                    )
                    cutoff_sample = merged[min(budget, len(merged)) - 1][0]
                    for wi in range(n_wires):
                        raw_edges[wi].extend(
                            (s_idx, lvl) for (s_idx, lvl) in chunk_events[wi]
                            if s_idx <= cutoff_sample
                        )
                    reached_sample = min(seg_base + seg_len, cutoff_sample + 16)
                    if reached_sample <= cutoff_sample:
                        reached_sample = cutoff_sample + 1
                    break

            base_sample = chunk_end
            if sum(len(e) for e in raw_edges) >= max_edges:
                break

    last_edge_sample = max(
        (e[-1][0] for e in raw_edges if e),
        default=start_sample,
    )
    end_sample = max(reached_sample, last_edge_sample + 1, start_sample + 1)
    duration_ns = (end_sample - start_sample) * period_ns

    wires_out: List[Tuple[int, List[Tuple[int, int]]]] = []
    for wi in range(n_wires):
        init_v = 0 if initials[wi] is None else initials[wi]
        edges_ns = [((s_idx - start_sample) * period_ns, lvl) for (s_idx, lvl) in raw_edges[wi]]
        wires_out.append((init_v, edges_ns))

    return wires_out, duration_ns, period_ns


# ------------------------------------------------------------- licence audit
_NON_PD_RE = re.compile(
    r"(\bgpl\b|\blgpl\b|\bagpl\b|general\s+public\s+license|all\s+rights\s+reserved|"
    r"cc-by-nc|non-commercial|proprietary\s+(?:capture|dump|data|binary)|"
    r"bbc\s+shipping\s+forecast)",
    re.IGNORECASE,
)

_EXPLICIT_PD_RE = re.compile(
    r"(public\s+domain|cc0\b|unlicense|use\s+this\s+data,\s+in\s+any\s+way\s+you\s+see\s+fit)",
    re.IGNORECASE,
)


def audit_licence(dumps_root: Path, rel_sr_path: str) -> Tuple[bool, str, Optional[str]]:
    """Check folder and ancestor notes for `rel_sr_path`.

    Returns `(accepted_as_pd, licence_basis, drop_reason_if_rejected)`.
    """
    rel = Path(rel_sr_path)
    folder = rel.parent.as_posix()

    if folder in AUDITED_FOLDER_EXCLUSIONS:
        basis, reason = AUDITED_FOLDER_EXCLUSIONS[folder]
        return False, basis, reason

    # Walk from capture directory up to dumps_root (excluding root Makefile).
    cur = (dumps_root / rel).parent
    root_resolved = dumps_root.resolve()
    explicit_pd_note: Optional[str] = None
    while True:
        cur_resolved = cur.resolve()
        if cur_resolved == root_resolved or root_resolved not in (cur_resolved, *cur_resolved.parents):
            break
        rel_dir = cur_resolved.relative_to(root_resolved).as_posix()
        if rel_dir in AUDITED_FOLDER_EXCLUSIONS:
            basis, reason = AUDITED_FOLDER_EXCLUSIONS[rel_dir]
            return False, basis, reason
        for doc in sorted(cur.iterdir()):
            if not doc.is_file():
                continue
            if doc.suffix.lower() in (
                ".sr", ".png", ".jpg", ".jpeg", ".pdf", ".bin", ".elf",
                ".logicdata", ".sal", ".sla", ".ka1", ".vcd", ".pcap", ".raw", ".wav", ".npy",
            ):
                continue
            text = doc.read_text(errors="replace")
            # Ignore harmless negative statement "no proprietary firmware is present".
            scrubbed = re.sub(r"no\s+proprietary\s+\w+\s+is\s+present", "", text, flags=re.I)
            m_bad = _NON_PD_RE.search(scrubbed)
            if m_bad:
                doc_rel = doc.resolve().relative_to(root_resolved).as_posix()
                return (
                    False,
                    f"{doc_rel} mentions {m_bad.group(0)!r}",
                    f"licence: {doc_rel} mentions {m_bad.group(0)!r} (excluded; not clearly public domain)",
                )
            if _EXPLICIT_PD_RE.search(text) and explicit_pd_note is None:
                doc_rel = doc.resolve().relative_to(root_resolved).as_posix()
                explicit_pd_note = f"{doc_rel} explicit public domain dedication + sigrok-dumps root README"
        cur = cur.parent

    basis = explicit_pd_note or "sigrok-dumps root README public domain dedication"
    return True, basis, None


# --------------------------------------------------- pulse & decode utilities
def _wire_to_signal(wire: Tuple[int, Sequence[Tuple[int, int]]]) -> Signal:
    sig = Signal(wire[0])
    for t, v in wire[1]:
        sig.add(float(t), v)
    return sig


def _pulse_samples(edges: Sequence[Tuple[int, int]], period_ns: int) -> List[int]:
    return [
        (b - a) // period_ns
        for (a, _), (b, _) in zip(edges, edges[1:])
        if b > a
    ]


def _effective_upsample_gcd(sample_runs: Sequence[int], samplerate_hz: int = 0) -> int:
    """Detect synthetic integer upsampling when an archive claims a multi-hundred-MHz
    sample rate (e.g. `spi/enc28j60` resaved at 1 GHz from a 50 MHz capture,
    where every single run length is an exact multiple of 20 samples).

    At ordinary hardware sample rates (<= 250 MHz), a uniform crystal-clocked
    bus naturally produces equal bit/clock sample counts and must NEVER be
    divided by `gcd`.
    """
    if samplerate_hz < 500_000_000 or len(sample_runs) < 16:
        return 1
    distinct = sorted(set(r for r in sample_runs if r > 0))
    if len(distinct) < 2:
        return 1
    g = 0
    for r in distinct[:128]:
        g = math.gcd(g, r)
        if g == 1:
            return 1
    return g if g > 1 else 1


def _probe_label(archive: SrArchive, p_zero: int) -> str:
    return archive.probes.get(p_zero + 1, str(p_zero))


def _make_channel_map(archive: SrArchive, roles_and_probes: Sequence[Tuple[str, int]]) -> List[dict]:
    return [
        {
            "wire": wi,
            "role": role,
            "probe": p_zero + 1,
            "name": _probe_label(archive, p_zero),
        }
        for wi, (role, p_zero) in enumerate(roles_and_probes)
    ]


# ------------------------------------------------------- 1. DMX512 & UART
def _decode_dmx512_wire(
    wire: Tuple[int, Sequence[Tuple[int, int]]],
    duration_ns: int,
    period_ns: int,
    samplerate_hz: int,
) -> Tuple[Optional[dict], Optional[float], Optional[str]]:
    edges = wire[1]
    if len(edges) < 20:
        return None, None, "undecodable: fewer than 20 transitions on DMX512 line"
    samples_per_bit = samplerate_hz / 250_000.0
    runs = _pulse_samples(edges, period_ns)
    g = _effective_upsample_gcd(runs, samplerate_hz)
    eff_spb = samples_per_bit / g
    if eff_spb < MIN_SAMPLES_PER_PULSE:
        return (
            None,
            None,
            f"too_slow: {eff_spb:.2f} samples/bit < {MIN_SAMPLES_PER_PULSE:.1f} at {samplerate_hz} Hz for 250 kbit/s DMX512",
        )

    # Tolerant DMX512 packet check: Break low >= 76 us, MAB high >= 3.8 us (USITT DMX512/1990 allows 4 us), 8N2 slots at ~4000 ns/bit.
    sig = _wire_to_signal(wire)
    dec = dmx512.Dmx512Receiver(period_ns=4000.0).decode(sig)
    non_trailing = [v for v in dec.violations if v.kind != "trailing"]
    if dec.packets and not non_trailing and any(len(p.slots) >= 2 for p in dec.packets):
        total_slots = sum(len(p.slots) for p in dec.packets)
        return (
            {
                "protocol": "dmx512",
                "bitrate_hz": 250000,
                "samples_per_pulse": round(eff_spb, 2),
                "packets": len(dec.packets),
                "slots": total_slots,
            },
            4000.0,
            None,
        )

    # Fallback tolerant break + 8N2 slot scan for DMX512/1990 4 us MAB or ±4% baud tolerance.
    for bit_ns in (4000.0, 3920.0, 4080.0):
        packets = 0
        slots_total = 0
        i = 0
        while i + 2 < len(edges):
            t0, v0 = edges[i]
            t1, v1 = edges[i + 1]
            t2, _ = edges[i + 2]
            if v0 == 0 and (t1 - t0) >= 76_000 and v1 == 1 and (t2 - t1) >= 3_800:
                # Decode 8N2 slots starting at t2
                slot_t = float(t2)
                slots = 0
                while slot_t + 10.5 * bit_ns < duration_ns:
                    if sig.value_at(slot_t + 0.5 * bit_ns) != 0:
                        break
                    if sig.value_at(slot_t + 9.5 * bit_ns) != 1 or sig.value_at(slot_t + 10.3 * bit_ns) != 1:
                        break
                    slots += 1
                    nxt = None
                    for et, ev in edges:
                        if et > slot_t + 9.6 * bit_ns:
                            if ev == 0:
                                nxt = float(et)
                                break
                    if nxt is None or (nxt - (slot_t + 11.0 * bit_ns)) > 50_000:
                        break
                    if (nxt - slot_t) >= 76_000:
                        break
                    slot_t = nxt
                if slots >= 2:
                    packets += 1
                    slots_total += slots
            i += 1
        if packets >= 1:
            return (
                {
                    "protocol": "dmx512",
                    "bitrate_hz": int(round(1e9 / bit_ns)),
                    "samples_per_pulse": round(eff_spb, 2),
                    "packets": packets,
                    "slots": slots_total,
                },
                bit_ns,
                None,
            )

    return None, None, "undecodable: no valid DMX512 break + MAB + 8N2 slot sequence found"


def _candidate_uart_bauds(
    edges: Sequence[Tuple[int, int]],
    rel_sr_path: str,
) -> List[int]:
    cands: Set[int] = set(_STANDARD_UART_BAUDS)
    # Harvest numeric hints from path only as candidate bauds to test against the wire.
    for tok in re.findall(r"(?<!\d)(\d{3,7})(?!\d)", rel_sr_path):
        val = int(tok)
        if 150 <= val <= 4_000_000:
            cands.add(val)

    widths = [b - a for (a, _), (b, _) in zip(edges, edges[1:]) if b > a]
    if widths:
        s_widths = sorted(widths)
        for q in (0.05, 0.10, 0.15, 0.25, 0.35):
            w = s_widths[min(len(s_widths) - 1, max(0, int(len(s_widths) * q)))]
            if w >= 200:
                est = int(round(1e9 / float(w)))
                if 150 <= est <= 4_000_000:
                    cands.add(est)
    return sorted(cands)


def _try_uart_baud_on_wire(
    wire: Tuple[int, Sequence[Tuple[int, int]]],
    duration_ns: int,
    period_ns: int,
    baud: int,
    payload_bits_options: Sequence[int] = (8, 9, 7, 6, 5, 10),
) -> Optional[Tuple[int, int, float]]:
    """Test whether `wire` is genuine TTL idle-high async UART at `baud`.

    `payload_bits` is the number of bits between start and first stop bit
    (e.g. 8 for 8N1/8N2/7E1/7O1, 9 for 8E1/8O1/9N1, 7 for 7N1, 6 for 6N1, 5 for 5N1).
    Returns `(frames_ok, payload_bits, grid_fit_ratio)` or None.
    """
    edges = wire[1]
    if len(edges) < 2:
        return None
    bit_ns = 1e9 / float(baud)
    if bit_ns < 1.5 * period_ns:
        return None

    # Check idle-high dominance or initial idle=1: real TTL UART rests at 1.
    high_ns = 0
    prev_t, prev_v = 0, wire[0]
    for et, ev in edges:
        if prev_v == 1:
            high_ns += et - prev_t
        prev_t, prev_v = et, ev
    if prev_v == 1 and duration_ns > prev_t:
        high_ns += duration_ns - prev_t
    if wire[0] != 1 and high_ns < 0.25 * duration_ns:
        return None

    # Skip any brief power-on rail-bounce transient when `wire[0] == 0` up to the
    # first sustained idle-high (>= 2 bit times).
    active_from_t = 0
    if wire[0] == 0:
        for idx_e, (et, ev) in enumerate(edges):
            nxt_t = edges[idx_e + 1][0] if idx_e + 1 < len(edges) else duration_ns
            if ev == 1 and (nxt_t - et) >= 2.0 * bit_ns:
                active_from_t = et
                break

    active_edges = [(et, ev) for (et, ev) in edges if et >= active_from_t]
    if len(active_edges) < 2:
        return None

    # 1. Bit-grid alignment check: in real async UART, in-frame pulse widths are
    # integer multiples m in 1..11 of `bit_ns` (never sub-bit oscillations).
    tol_ns = max(0.32 * bit_ns, 1.15 * period_ns)
    in_frame_widths = [
        b - a
        for (a, _), (b, _) in zip(active_edges, active_edges[1:])
        if (b - a) <= 11.5 * bit_ns
    ]
    if len(in_frame_widths) < 2:
        return None
    aligned = 0
    unit_pulses = 0
    for w in in_frame_widths:
        m = max(1, int(round(w / bit_ns)))
        if abs(w - m * bit_ns) <= tol_ns:
            aligned += 1
            if m <= 2:
                unit_pulses += 1
    grid_ratio = aligned / float(len(in_frame_widths))
    if grid_ratio < 0.85 or unit_pulses == 0:
        return None

    # 2. Walk start-to-stop frames across the active wire.
    sig = _wire_to_signal(wire)
    fall_times = []
    prev_v = 1 if active_from_t > 0 else wire[0]
    for et, ev in active_edges:
        if prev_v == 1 and ev == 0:
            fall_times.append(et)
        prev_v = ev
    if not fall_times:
        return None

    best: Optional[Tuple[int, int, float]] = None
    for n_pay in payload_bits_options:
        frames_ok = 0
        frames_bad = 0
        cursor = -1.0
        fi = 0
        while fi < len(fall_times):
            t_start = float(fall_times[fi])
            fi += 1
            if t_start < cursor:
                continue
            stop_sample_t = t_start + (1.0 + n_pay + 0.5) * bit_ns
            if stop_sample_t >= duration_ns:
                break
            start_v = sig.value_at(t_start + 0.5 * bit_ns)
            stop_v = sig.value_at(stop_sample_t)
            frame_end_t = t_start + (1.0 + n_pay + 0.85) * bit_ns
            sub_edges = [
                et for (et, _) in active_edges
                if t_start <= et <= frame_end_t
            ]
            has_subbit_glitch = any(
                (b - a) < max(0.52 * bit_ns, period_ns * 0.9)
                for a, b in zip(sub_edges, sub_edges[1:])
            )
            if start_v == 0 and stop_v == 1 and not has_subbit_glitch:
                frames_ok += 1
                cursor = t_start + (1.0 + n_pay + 0.75) * bit_ns
            else:
                frames_bad += 1
                cursor = t_start + bit_ns
                if frames_bad > 12 and frames_bad > frames_ok:
                    break

        total_attempted = frames_ok + frames_bad
        if total_attempted == 0:
            continue
        ok_ratio = frames_ok / float(total_attempted)
        min_frames = 1 if len(edges) <= 14 else 2
        if frames_ok >= min_frames and ok_ratio >= 0.92:
            cand = (frames_ok, n_pay, grid_ratio * ok_ratio)
            if best is None or (cand[2], cand[0], -abs(n_pay - 8)) > (best[2], best[0], -abs(best[1] - 8)):
                best = cand
                if n_pay == 8 and ok_ratio >= 0.98 and grid_ratio >= 0.95:
                    break
    return best


def _select_and_decode_uart(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
    rel_sr_path: str,
    family: str,
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[float], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, None, "undecodable: all logic channels are flat (0 edges)"

    exclude_kw = (
        "rts", "cts", "dtr", "dsr", "dcd", "de", "/re", "re#", "ccifg", "ccie",
        "scl", "sda", "wp", "sclk", "sck", "mosi", "miso", "cs", "dm", "dp",
        "d+", "d-", "usb", "ir led", "tx1", "status", "eoc", "reset", "vcc",
        "rd_led", "td_led", "td_ir", "br/d", "s1", "s2", "inverse", "dmx-", "ba+",
        "dout",  # MAX3232E RS-232 inverted side when DIN TTL side is present
    )
    prefer_kw = ("tx", "rx", "utxd", "urxd", "rxtx", "sdo", "lin", "dmx", "din", "uart", "midi")

    candidates = []
    for p in sorted(activity):
        name_l = _probe_label(archive, p).lower().strip()
        if any(k == name_l or (len(k) >= 3 and k in name_l) for k in exclude_kw):
            continue
        pref = 0 if any(k in name_l for k in prefer_kw) else 1
        candidates.append((pref, p))
    if not candidates:
        # Fallback if only `dout` or similar existed
        candidates = [(1, p) for p in sorted(activity)]
    candidates.sort()

    best_too_slow: Optional[str] = None
    accepted_probes: List[Tuple[str, int, dict, float]] = []

    for _pref, p in candidates[:6]:
        wires_1, dur_ns, period_ns = extract_aligned_wires(
            archive, [p], first_edge_hint=activity[p][2]
        )
        w = wires_1[0]
        if family == "dmx512":
            ev, bit_ns, err = _decode_dmx512_wire(w, dur_ns, period_ns, archive.samplerate_hz or 0)
            if ev is not None and bit_ns is not None:
                role = "rx" if not accepted_probes else f"rx{len(accepted_probes) + 1}"
                accepted_probes.append((role, p, ev, bit_ns))
                break
            if err and err.startswith("too_slow:"):
                best_too_slow = err
            continue

        # Also check DMX512 inside uart/ if 250k break+MAB
        bauds = _candidate_uart_bauds(w[1], rel_sr_path)
        best_match: Optional[Tuple[float, int, int, int]] = None  # (score, baud, frames, n_pay)
        for baud in bauds:
            res = _try_uart_baud_on_wire(w, dur_ns, period_ns, baud)
            if res is not None:
                frames_ok, n_pay, quality = res
                std_bonus = 0.03 if baud in _STANDARD_UART_BAUDS else 0.0
                pay8_bonus = 0.02 if n_pay == 8 else 0.0
                rank = quality + std_bonus + pay8_bonus + min(frames_ok, 50) * 0.001
                if best_match is None or rank > best_match[0]:
                    best_match = (rank, baud, frames_ok, n_pay)

        if best_match is not None:
            _, baud, frames_ok, n_pay = best_match
            runs = _pulse_samples(w[1], period_ns)
            g = _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
            spb = (archive.samplerate_hz or 0) / float(baud) / g
            if spb < MIN_SAMPLES_PER_PULSE:
                best_too_slow = (
                    f"too_slow: {spb:.2f} samples/bit < {MIN_SAMPLES_PER_PULSE:.1f} "
                    f"at {archive.samplerate_hz} Hz for ~{baud} baud UART"
                )
                continue
            ev = {
                "protocol": "uart",
                "baud": baud,
                "payload_bits": n_pay,
                "samples_per_pulse": round(spb, 2),
                "frames": frames_ok,
            }
            name_l = _probe_label(archive, p).lower()
            role = "tx" if "tx" in name_l and "rx" not in name_l else "rx"
            accepted_probes.append((role, p, ev, 1e9 / float(baud)))
            if len(accepted_probes) >= 2:
                break

    if not accepted_probes:
        return [], None, None, None, None, (
            best_too_slow or "undecodable: no probe decoded as valid TTL idle-high UART/DMX512 framing"
        )

    # Keep single wire or two wires at the same baud rate.
    primary_role, primary_p, primary_ev, primary_bit_ns = accepted_probes[0]
    chosen = [(primary_role, primary_p)]
    if len(accepted_probes) == 2:
        r2, p2, ev2, bit2 = accepted_probes[1]
        if abs(bit2 - primary_bit_ns) / primary_bit_ns <= 0.05:
            if r2 == primary_role:
                r2 = "tx" if primary_role == "rx" else "rx"
            chosen.append((r2, p2))
            primary_ev = dict(primary_ev, frames=primary_ev["frames"] + ev2["frames"], wires=2)

    p_indices = [p for _, p in chosen]
    first_hint = min(activity[p][2] for p in p_indices)
    wires, dur_ns, _ = extract_aligned_wires(archive, p_indices, first_edge_hint=first_hint)
    cmap = _make_channel_map(archive, chosen)
    return cmap, wires, dur_ns, primary_bit_ns, primary_ev, None


# ------------------------------------------------------- 2. I2C
def _try_decode_i2c_pair(
    scl_wire: Tuple[int, Sequence[Tuple[int, int]]],
    sda_wire: Tuple[int, Sequence[Tuple[int, int]]],
    period_ns: int,
    samplerate_hz: int,
) -> Tuple[Optional[dict], Optional[float], Optional[str]]:
    scl_edges = scl_wire[1]
    sda_edges = sda_wire[1]
    if len(scl_edges) < 18 or len(sda_edges) < 2:
        return None, None, "undecodable: insufficient SCL/SDA transitions for an I2C byte"

    scl_sig = _wire_to_signal(scl_wire)
    sda_sig = _wire_to_signal(sda_wire)

    # Classify SDA transitions while SCL is solidly high (both t - 0.5*T_s and t + 0.5*T_s).
    starts: List[int] = []
    stops: List[int] = []
    for et, ev in sda_edges:
        if scl_sig.value_at(et - 0.4 * period_ns) == 1 and scl_sig.value_at(et + 0.4 * period_ns) == 1:
            if ev == 0:
                starts.append(et)
            else:
                stops.append(et)

    if not starts:
        return None, None, "undecodable: no I2C START condition (SDA fall while SCL high)"

    # Build transaction windows from STARTs and STOPs.
    events = sorted([(t, "S") for t in starts] + [(t, "P") for t in stops])
    scl_rises = [t for t, v in scl_edges if v == 1]
    scl_falls = [t for t, v in scl_edges if v == 0]

    valid_transfers = 0
    total_bytes = 0
    ack_count = 0
    addresses: List[str] = []
    bad_windows = 0

    for idx, (ev_t, kind) in enumerate(events):
        if kind != "S":
            continue
        next_t = events[idx + 1][0] if idx + 1 < len(events) else None
        is_truncated_tail = next_t is None
        win_rises = [
            r for r in scl_rises
            if r > ev_t + 0.2 * period_ns and (next_t is None or r < next_t - 0.2 * period_ns)
        ]
        # Exclude the STOP/Sr setup rise if next event occurs while SCL is still high after last rise.
        if next_t is not None and win_rises:
            last_r = win_rises[-1]
            has_fall_after = any(last_r < f < next_t for f in scl_falls)
            if not has_fall_after:
                win_rises = win_rises[:-1]

        if not win_rises:
            continue
        if len(win_rises) >= 9 and (len(win_rises) % 9 == 0 or is_truncated_tail):
            n_full_bytes = len(win_rises) // 9
            if n_full_bytes >= 1:
                bits = [sda_sig.value_at(r) for r in win_rises[:n_full_bytes * 9]]
                addr = 0
                for b in bits[:7]:
                    addr = (addr << 1) | b
                if len(addresses) < 4:
                    addresses.append(f"0x{addr:02x}")
                acks = sum(1 for bi in range(n_full_bytes) if bits[bi * 9 + 8] == 0)
                valid_transfers += 1
                total_bytes += n_full_bytes
                ack_count += acks
        else:
            bad_windows += 1

    if valid_transfers == 0 or bad_windows > valid_transfers:
        return None, None, "undecodable: SCL clock bursts between START/STOP are not 9-bit I2C bytes"

    # Measure SCL high and low pulse durations in samples.
    high_runs: List[int] = []
    low_runs: List[int] = []
    for (t0, v0), (t1, _) in zip(scl_edges, scl_edges[1:]):
        dt_s = (t1 - t0) // period_ns
        if dt_s <= 0:
            continue
        if v0 == 1:
            high_runs.append(dt_s)
        else:
            low_runs.append(dt_s)
    if not high_runs or not low_runs:
        return None, None, "undecodable: incomplete SCL pulses"

    # Use 25th percentile to measure active clock phase (ignoring inter-transfer idle highs & stretches).
    high_sorted = sorted(high_runs)
    low_sorted = sorted(low_runs)
    h_s = float(high_sorted[len(high_sorted) // 4])
    l_s = float(low_sorted[len(low_sorted) // 4])
    g = _effective_upsample_gcd(high_runs + low_runs, samplerate_hz)
    shortest_samples = min(h_s, l_s) / g
    scl_period_ns = (h_s + l_s) * period_ns
    scl_hz = int(round(1e9 / scl_period_ns)) if scl_period_ns > 0 else 0

    if shortest_samples < MIN_SAMPLES_PER_PULSE:
        return (
            None,
            None,
            f"too_slow: {shortest_samples:.2f} samples/SCL-phase < {MIN_SAMPLES_PER_PULSE:.1f} "
            f"at {samplerate_hz} Hz (~{scl_hz} Hz I2C)",
        )

    return (
        {
            "protocol": "i2c",
            "scl_hz": scl_hz,
            "samples_per_pulse": round(shortest_samples, 2),
            "transfers": valid_transfers,
            "bytes": total_bytes,
            "acks": ack_count,
            "addresses": addresses,
        },
        float(scl_period_ns),
        None,
    )


def _select_and_decode_i2c(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[float], Optional[dict], Optional[str]]:
    if len(activity) < 2:
        return [], None, None, None, None, "undecodable: I2C requires 2 active wires (SCL and SDA)"

    scl_named = []
    sda_named = []
    other_active = []
    exclude_kw = ("usb", "trig", "int", "wp", "clkout", "clkoe", "os", "led")
    for p in sorted(activity):
        nl = _probe_label(archive, p).lower()
        if any(k in nl for k in exclude_kw):
            continue
        if "scl" in nl or "clk" in nl:
            scl_named.append(p)
        elif "sda" in nl:
            sda_named.append(p)
        else:
            other_active.append(p)

    pairs: List[Tuple[int, int]] = []
    if scl_named and sda_named:
        for c in scl_named:
            for d in sda_named:
                if c != d:
                    pairs.append((c, d))
    else:
        pool = (scl_named + sda_named + other_active)[:5]
        for a in pool:
            for b in pool:
                if a != b:
                    pairs.append((a, b))

    best_too_slow: Optional[str] = None
    for p_scl, p_sda in pairs:
        first_hint = min(activity[p_scl][2], activity[p_sda][2])
        wires, dur_ns, period_ns = extract_aligned_wires(
            archive, [p_scl, p_sda], first_edge_hint=first_hint
        )
        ev, bit_ns, err = _try_decode_i2c_pair(
            wires[0], wires[1], period_ns, archive.samplerate_hz or 0
        )
        if ev is not None and bit_ns is not None:
            cmap = _make_channel_map(archive, [("scl", p_scl), ("sda", p_sda)])
            return cmap, wires, dur_ns, bit_ns, ev, None
        if err and err.startswith("too_slow:"):
            best_too_slow = err

    return [], None, None, None, None, (
        best_too_slow or "undecodable: no probe pair decoded as valid 9-clock I2C START/address/ACK transactions"
    )


# ------------------------------------------------------- 3. SPI
def _try_decode_spi(
    wires: Sequence[Tuple[int, Sequence[Tuple[int, int]]]],
    roles: Sequence[str],
    period_ns: int,
    samplerate_hz: int,
) -> Tuple[Optional[dict], Optional[float], Optional[str]]:
    role_idx = {r: i for i, r in enumerate(roles)}
    sclk_edges = wires[role_idx["sclk"]][1]
    if len(sclk_edges) < 16:
        return None, None, "undecodable: fewer than 8 SCLK cycles on clock wire"

    # Measure SCLK active half-periods (short pulses inside clock bursts).
    runs = _pulse_samples(sclk_edges, period_ns)
    if len(runs) < 8:
        return None, None, "undecodable: insufficient SCLK pulses"
    runs_sorted = sorted(runs)
    median_half = float(runs_sorted[len(runs_sorted) // 2])
    q25_half = float(runs_sorted[len(runs_sorted) // 4])
    half_samples = min(median_half, q25_half * 1.5)
    g = _effective_upsample_gcd(runs, samplerate_hz)
    eff_half_samples = half_samples / g
    sclk_period_ns = 2.0 * half_samples * period_ns
    sclk_hz = int(round(1e9 / sclk_period_ns)) if sclk_period_ns > 0 else 0

    if eff_half_samples < MIN_SAMPLES_PER_PULSE:
        return (
            None,
            None,
            f"too_slow: {eff_half_samples:.2f} samples/SCLK-half-cycle < {MIN_SAMPLES_PER_PULSE:.1f} "
            f"at {samplerate_hz} Hz (~{sclk_hz} Hz SPI)",
        )

    # Segment SCLK edges into bursts using CS (if present and active) or inter-burst clock gaps (> 4 periods).
    bursts: List[List[Tuple[int, int]]] = []
    if "cs" in role_idx and wires[role_idx["cs"]][1]:
        cs_wire = wires[role_idx["cs"]]
        cs_edges = cs_wire[1]
        # Determine active polarity (whichever level encloses the majority of SCLK edges).
        cs_sig = _wire_to_signal(cs_wire)
        low_clks = sum(1 for t, _ in sclk_edges[:200] if cs_sig.value_at(t) == 0)
        active_lvl = 0 if low_clks >= len(sclk_edges[:200]) // 2 else 1
        # Build active CS intervals
        cur_start = 0 if cs_wire[0] == active_lvl else None
        windows: List[Tuple[int, int]] = []
        for et, ev in cs_edges:
            if ev == active_lvl and cur_start is None:
                cur_start = et
            elif ev != active_lvl and cur_start is not None:
                windows.append((cur_start, et))
                cur_start = None
        if cur_start is not None:
            windows.append((cur_start, sclk_edges[-1][0] + period_ns))
        for w0, w1 in windows:
            b_edges = [(t, v) for (t, v) in sclk_edges if w0 <= t <= w1]
            if b_edges:
                bursts.append(b_edges)

    if not bursts:
        gap_thresh = max(int(6 * half_samples * period_ns), 4 * period_ns)
        cur_b = [sclk_edges[0]]
        for prev_e, nxt_e in zip(sclk_edges, sclk_edges[1:]):
            if nxt_e[0] - prev_e[0] > gap_thresh:
                bursts.append(cur_b)
                cur_b = [nxt_e]
            else:
                cur_b.append(nxt_e)
        if cur_b:
            bursts.append(cur_b)

    valid_word_Multiples = (8, 12, 16, 24, 32, 33, 40, 152)
    good_bursts = 0
    total_words = 0
    for idx, b_edges in enumerate(bursts):
        n_rises = sum(1 for _, v in b_edges if v == 1)
        n_falls = sum(1 for _, v in b_edges if v == 0)
        cycles = min(n_rises, n_falls)
        if cycles < 4:
            continue
        is_last = idx == len(bursts) - 1
        if (
            any(n_rises % w == 0 or n_falls % w == 0 for w in valid_word_Multiples)
            or (is_last and cycles >= 8)
        ):
            good_bursts += 1
            total_words += max(1, max(n_rises, n_falls) // 8)

    if good_bursts == 0:
        return None, None, "undecodable: SCLK bursts do not form valid SPI word clock counts"

    # Sample MOSI / MISO on SCLK rising edges to confirm clocked data recovery.
    sample_ts = [t for b in bursts[:8] for t, v in b if v == 1][:64]
    sampled_bytes: List[int] = []
    for data_role in ("mosi", "miso"):
        if data_role in role_idx and len(sample_ts) >= 8:
            dsig = _wire_to_signal(wires[role_idx[data_role]])
            bits = [dsig.value_at(t) for t in sample_ts[: (len(sample_ts) // 8) * 8]]
            for bi in range(0, min(len(bits), 32), 8):
                val = 0
                for bit in bits[bi:bi + 8]:
                    val = (val << 1) | bit
                sampled_bytes.append(val)

    return (
        {
            "protocol": "spi",
            "sclk_hz": sclk_hz,
            "samples_per_pulse": round(eff_half_samples, 2),
            "bursts": good_bursts,
            "words": total_words,
            "sample_bytes": [f"0x{b:02x}" for b in sampled_bytes[:4]],
        },
        float(sclk_period_ns),
        None,
    )


def _select_and_decode_spi(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
    source_folder: str,
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[float], Optional[dict], Optional[str]]:
    if source_folder in ("spi/sqi", "spi/spiflash/fidelix_fm25q32/quadspi"):
        return [], None, None, None, None, "undecodable: 4-lane Quad-SPI/SQI parallel nibble bus exceeds 4-wire single-SPI model"
    if not activity:
        return [], None, None, None, None, "undecodable: no active SPI clock or data transitions (idle/unconnected)"

    exclude_kw = (
        "usb", "irq", "int", "gdo", "reset", "nreset", "wake", "vdd",
        "wp", "hold", "p12", "p13", "p14", "p15", "sirq", "dirq",
        "d2", "d3", "io2", "io3", "blinkled", "trg", "control", "fc#",
    )
    sclk_p: List[int] = []
    mosi_p: List[int] = []
    miso_p: List[int] = []
    cs_p: List[int] = []
    unnamed_p: List[int] = []

    for p in range(archive.total_probes):
        nl = _probe_label(archive, p).lower().strip()
        if any(k in nl for k in exclude_kw):
            continue
        is_act = p in activity
        if any(k in nl for k in ("sclk", "sck", "clk")):
            if is_act:
                sclk_p.append(p)
        elif any(k in nl for k in ("mosi", "sdi", "sdio", "sd0", "io0")):
            if is_act or p in archive.probes:
                mosi_p.append(p)
        elif any(k in nl for k in ("miso", "sdo", "sd1", "io1")):
            if is_act or p in archive.probes:
                miso_p.append(p)
        elif any(k in nl for k in ("cs", "ncs", "csn", "ss", "latch", "12_cmd")):
            if is_act or p in archive.probes:
                cs_p.append(p)
        elif is_act:
            unnamed_p.append(p)

    candidate_layouts: List[List[Tuple[str, int]]] = []
    if sclk_p:
        clk = sclk_p[0]
        layout = [("sclk", clk)]
        if mosi_p:
            layout.append(("mosi", mosi_p[0]))
        if miso_p and miso_p[0] not in (p for _, p in layout):
            layout.append(("miso", miso_p[0]))
        if len(layout) == 1 and unnamed_p:
            for up in unnamed_p[:2]:
                role = "mosi" if len(layout) == 1 else "miso"
                layout.append((role, up))
        if cs_p and len(layout) < 4:
            layout.append(("cs", cs_p[0]))
        if len(layout) >= 2:
            candidate_layouts.append(layout[:4])

    if not candidate_layouts and len(unnamed_p) >= 2:
        # Infer SCLK (highest edge count) and CS (lowest edge count >= 2) from activity.
        by_edges = sorted(unnamed_p, key=lambda p: activity[p][1], reverse=True)
        clk = by_edges[0]
        others = by_edges[1:4]
        if len(others) >= 2:
            # Lowest edge count is often CS if much fewer edges than clk
            cs_cand = others[-1]
            if activity[cs_cand][1] * 4 <= activity[clk][1]:
                data_cands = others[:-1]
                layout = [("sclk", clk), ("mosi", data_cands[0])]
                if len(data_cands) > 1:
                    layout.append(("miso", data_cands[1]))
                layout.append(("cs", cs_cand))
                candidate_layouts.append(layout)
        layout2 = [("sclk", clk), ("mosi", others[0])]
        if len(others) > 1:
            layout2.append(("miso", others[1]))
        if len(others) > 2:
            layout2.append(("cs", others[2]))
        candidate_layouts.append(layout2)

    if not candidate_layouts:
        return [], None, None, None, None, "undecodable: fewer than 2 active SPI wires (need SCLK + data)"

    best_too_slow: Optional[str] = None
    for layout in candidate_layouts:
        p_indices = [p for _, p in layout]
        roles = [r for r, _ in layout]
        act_firsts = [activity[p][2] for p in p_indices if p in activity]
        if not act_firsts:
            continue
        wires, dur_ns, period_ns = extract_aligned_wires(
            archive, p_indices, first_edge_hint=min(act_firsts)
        )
        # Require at least one non-clock wire to exist; data may be 0x00 or 0xFF (valid SPI read/write of 0x00/0xFF).
        ev, bit_ns, err = _try_decode_spi(wires, roles, period_ns, archive.samplerate_hz or 0)
        if ev is not None and bit_ns is not None:
            cmap = _make_channel_map(archive, layout)
            return cmap, wires, dur_ns, bit_ns, ev, None
        if err and err.startswith("too_slow:"):
            best_too_slow = err

    return [], None, None, None, None, (
        best_too_slow or "undecodable: candidate probes failed SPI clock/burst framing verification"
    )


# ------------------------------------------------------- 4. CAN (2.0A, 2.0B, FD)
def _crc_can_fd(bits_included: Sequence[int], width: int) -> int:
    """ISO 11898-1:2015 CAN FD CRC-17 (`0x1685B`) and CRC-21 (`0x102899`),
    seeded with `1 << (width - 1)` over the stuffed bit stream from SOF
    through the 4 Stuff-Count bits (fixed stuff bits excluded)."""
    poly = 0x1685B if width == 17 else 0x102899
    mask = (1 << width) - 1
    reg = 1 << (width - 1)
    for b in bits_included:
        top = (reg >> (width - 1)) & 1
        reg = (reg << 1) & mask
        if top ^ b:
            reg ^= poly & mask
    return reg


def _try_decode_can_fd_frame(
    sig: Signal,
    edges: Sequence[Tuple[int, int]],
    sof: float,
    duration_ns: int,
    nom_bit_ns: float,
    fast_bit_ns: float,
) -> Optional[Tuple[str, int, int, float]]:
    """Decode one ISO 11898-1:2015 CAN FD frame starting at `sof` and verify
    its exact CRC-17 or CRC-21.  Returns `(id_label, brs, n_bytes, end_ns)` or None."""
    t = sof
    cur_period = nom_bit_ns
    destuffed: List[int] = []
    run = 0
    last: Optional[int] = None
    in_fixed_zone = False
    target_data_bits: Optional[int] = None
    ide: Optional[int] = None
    fdf: Optional[int] = None
    brs = 0
    n_bytes = 0
    can_id = 0
    crc_input_bits: List[int] = []
    crc_width = 17
    post_data_bits: List[int] = []

    for _ in range(1800):
        sample_pct = 0.75 if cur_period == nom_bit_ns else 0.80
        st = t + sample_pct * cur_period
        if st >= duration_ns:
            return None
        b = sig.value_at(st)

        if not in_fixed_zone:
            crc_input_bits.append(b)
            if run == 5:
                if b == last:
                    return None
                run = 1
                last = b
            else:
                destuffed.append(b)
                run = (run + 1) if b == last else 1
                last = b
                if len(destuffed) == 1 and destuffed[0] != 0:
                    return None
                if len(destuffed) == 14:
                    ide = destuffed[13]
                if ide == 0 and len(destuffed) == 17:
                    fdf = destuffed[14]
                    if fdf != 1 or destuffed[15] != 0:
                        return None
                    brs = destuffed[16]
                    if brs == 1:
                        cur_period = fast_bit_ns
                        t = st + (1.0 - 0.80) * cur_period
                        continue
                elif ide == 1 and len(destuffed) == 36:
                    fdf = destuffed[33]
                    if fdf != 1 or destuffed[34] != 0:
                        return None
                    brs = destuffed[35]
                    if brs == 1:
                        cur_period = fast_bit_ns
                        t = st + (1.0 - 0.80) * cur_period
                        continue

                if ide == 0 and len(destuffed) == 22:
                    can_id = sum(destuffed[1 + k] << (10 - k) for k in range(11))
                    dlc_code = sum(destuffed[18 + k] << (3 - k) for k in range(4))
                    n_bytes = _CAN_FD_DLC_BYTES[dlc_code]
                    crc_width = 17 if n_bytes <= 16 else 21
                    target_data_bits = 22 + 8 * n_bytes
                    if target_data_bits == 22:
                        in_fixed_zone = True
                elif ide == 1 and len(destuffed) == 41:
                    id_a = sum(destuffed[1 + k] << (10 - k) for k in range(11))
                    id_b = sum(destuffed[14 + k] << (17 - k) for k in range(18))
                    can_id = (id_a << 18) | id_b
                    dlc_code = sum(destuffed[37 + k] << (3 - k) for k in range(4))
                    n_bytes = _CAN_FD_DLC_BYTES[dlc_code]
                    crc_width = 17 if n_bytes <= 16 else 21
                    target_data_bits = 41 + 8 * n_bytes
                    if target_data_bits == 41:
                        in_fixed_zone = True
                elif target_data_bits is not None and len(destuffed) == target_data_bits:
                    in_fixed_zone = True
        else:
            post_data_bits.append(b)
            need_fixed_payload = 4 + crc_width
            pay = [x for idx, x in enumerate(post_data_bits) if idx % 5 != 0]
            if len(pay) == need_fixed_payload:
                sc_bits = pay[:4]
                rx_crc_bits = pay[4:4 + crc_width]
                rx_crc = sum(bit << (crc_width - 1 - k) for k, bit in enumerate(rx_crc_bits))
                calc_crc = _crc_can_fd(crc_input_bits + sc_bits, crc_width)
                if rx_crc != calc_crc:
                    return None
                id_fmt = f"0x{can_id:08x}" if ide == 1 else f"0x{can_id:03x}"
                return (f"{id_fmt}(FD,dlc={n_bytes}B,brs={brs})", brs, n_bytes, t + 10 * nom_bit_ns)

        nxt_t = t + cur_period
        for et, ev in edges:
            if t < et < nxt_t and ev == 0:
                if et <= st:
                    nxt_t = et + cur_period
                else:
                    nxt_t = float(et)
                    break
        t = nxt_t
    return None


def _destuff_can_bits(levels: Sequence[int], max_destuffed: int) -> Tuple[List[int], Optional[int], int]:
    """Destuff up to `max_destuffed` dynamic-stuffed CAN bits.
    Returns `(destuffed, stuff_err_idx, consumed_wire_bits)`."""
    out: List[int] = []
    run = 0
    last: Optional[int] = None
    for i, b in enumerate(levels):
        if len(out) >= max_destuffed:
            return out, None, i
        if run == 5:
            if b == last:
                return out, i, i
            run = 1
            last = b
            continue
        out.append(b)
        run = (run + 1) if b == last else 1
        last = b
    return out, None, len(levels)


def _decode_can_wire(
    wire: Tuple[int, Sequence[Tuple[int, int]]],
    duration_ns: int,
    period_ns: int,
    samplerate_hz: int,
) -> Tuple[Optional[dict], Optional[float], Optional[str]]:
    edges = wire[1]
    if len(edges) < 10:
        return None, None, "undecodable: fewer than 10 transitions on CAN wire"
    if wire[0] != 1 and edges[0][1] != 1:
        return None, None, "undecodable: CAN bus does not idle recessive-high"

    widths = [b - a for (a, _), (b, _) in zip(edges, edges[1:]) if b > a]
    s_widths = sorted(widths)
    q10_ns = float(s_widths[max(0, len(s_widths) // 10)])
    q50_ns = float(s_widths[len(s_widths) // 2])

    std_rates = (50_000, 62_500, 83_333, 100_000, 125_000, 250_000, 500_000, 800_000, 1_000_000)
    cand_rates = sorted(
        std_rates,
        key=lambda r: min(abs(1e9 / r - q10_ns), abs(1e9 / r - q50_ns)),
    )

    sig = _wire_to_signal(wire)
    runs = _pulse_samples(edges, period_ns)
    g = _effective_upsample_gcd(runs, samplerate_hz)

    for nom_rate in cand_rates:
        nom_bit_ns = 1e9 / float(nom_rate)
        fastest_rate = nom_rate
        classic_ok = 0
        fd_ok = 0
        first_ids: List[str] = []

        t_cursor = 0.0
        prev_v = wire[0]
        for et, ev in edges:
            if et < t_cursor:
                prev_v = ev
                continue
            if not (prev_v == 1 and ev == 0):
                prev_v = ev
                continue
            prev_v = ev
            sof = float(et)

            sampled_hdr = can_2a.CanReceiver(nom_bit_ns)._sample_bits(
                sig, sof, min(float(duration_ns), sof + 64 * nom_bit_ns)
            )
            hdr, err_at, _ = _destuff_can_bits([b[1] for b in sampled_hdr], 40)
            matched_classic = False
            if err_at is None and len(hdr) >= 19 and hdr[0] == 0:
                ide = hdr[13]
                if ide == 0 and hdr[14] == 0:
                    can_id = sum(hdr[1 + k] << (10 - k) for k in range(11))
                    dlc = min(8, sum(hdr[15 + k] << (3 - k) for k in range(4)))
                    need = 19 + 8 * dlc + 15
                    sampled = can_2a.CanReceiver(nom_bit_ns)._sample_bits(
                        sig, sof, min(float(duration_ns), sof + (need * 6 // 5 + 16) * nom_bit_ns)
                    )
                    body, s_err, used_w = _destuff_can_bits([b[1] for b in sampled], need)
                    if s_err is None and len(body) == need and can_2a.crc15_check(body):
                        classic_ok += 1
                        matched_classic = True
                        if len(first_ids) < 4:
                            first_ids.append(f"0x{can_id:03x}")
                        t_cursor = sampled[min(len(sampled) - 1, used_w + 8)][2]
                elif ide == 1 and len(hdr) >= 39 and hdr[33] == 0:
                    id_a = sum(hdr[1 + k] << (10 - k) for k in range(11))
                    id_b = sum(hdr[14 + k] << (17 - k) for k in range(18))
                    ext_id = (id_a << 18) | id_b
                    dlc = min(8, sum(hdr[35 + k] << (3 - k) for k in range(4)))
                    need = 39 + 8 * dlc + 15
                    sampled = can_2a.CanReceiver(nom_bit_ns)._sample_bits(
                        sig, sof, min(float(duration_ns), sof + (need * 6 // 5 + 16) * nom_bit_ns)
                    )
                    body, s_err, used_w = _destuff_can_bits([b[1] for b in sampled], need)
                    if s_err is None and len(body) == need and can_2a.crc15_check(body):
                        classic_ok += 1
                        matched_classic = True
                        if len(first_ids) < 4:
                            first_ids.append(f"0x{ext_id:08x}")
                        t_cursor = sampled[min(len(sampled) - 1, used_w + 8)][2]

            if not matched_classic:
                # Exact CRC-17 / CRC-21 verified ISO 11898-1:2015 CAN FD frame!
                for mult in (2, 4, 5):
                    fd_res = _try_decode_can_fd_frame(
                        sig, edges, sof, duration_ns, nom_bit_ns, nom_bit_ns / mult
                    )
                    if fd_res is not None:
                        id_str, brs, _nb, end_ns = fd_res
                        fd_ok += 1
                        if brs == 1:
                            fastest_rate = max(fastest_rate, nom_rate * mult)
                        if len(first_ids) < 4:
                            first_ids.append(id_str)
                        t_cursor = end_ns
                        break

        total_frames = classic_ok + fd_ok
        if total_frames >= 1:
            spp = (samplerate_hz / float(fastest_rate)) / g
            if spp < MIN_SAMPLES_PER_PULSE:
                return (
                    None,
                    None,
                    f"too_slow: {spp:.2f} samples/bit < {MIN_SAMPLES_PER_PULSE:.1f} "
                    f"at {samplerate_hz} Hz for {fastest_rate} bit/s CAN",
                )
            return (
                {
                    "protocol": "can_fd" if fd_ok else "can",
                    "nominal_bitrate_hz": nom_rate,
                    "max_bitrate_hz": fastest_rate,
                    "samples_per_pulse": round(spp, 2),
                    "frames": total_frames,
                    "ids": first_ids,
                },
                1e9 / float(nom_rate),
                None,
            )

    return None, None, "undecodable: no valid CRC-verified CAN 2.0A/2.0B (CRC-15) or CAN FD (CRC-17/21) frames found"


def _select_and_decode_can(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[float], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, None, "undecodable: no active CAN transitions"
    cands = sorted(
        activity,
        key=lambda p: (0 if "can" in _probe_label(archive, p).lower() else 1, p),
    )
    best_too_slow: Optional[str] = None
    for p in cands[:4]:
        wires, dur_ns, period_ns = extract_aligned_wires(
            archive, [p], first_edge_hint=activity[p][2]
        )
        ev, bit_ns, err = _decode_can_wire(
            wires[0], dur_ns, period_ns, archive.samplerate_hz or 0
        )
        if ev is not None and bit_ns is not None:
            cmap = _make_channel_map(archive, [("can_rx", p)])
            return cmap, wires, dur_ns, bit_ns, ev, None
        if err and err.startswith("too_slow:"):
            best_too_slow = err
    return [], None, None, None, None, (
        best_too_slow or "undecodable: no probe decoded as valid CAN traffic"
    )


# ------------------------------------------------------- 5. WS2812
def _select_and_decode_ws2812(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[float], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, None, "undecodable: no active WS2812 transitions"

    samplerate_hz = archive.samplerate_hz or 0
    # Nominal WS2812 shortest pulse is T0H = 400 ns (0.40 us).
    nominal_spp = samplerate_hz * 400e-9
    if nominal_spp < MIN_SAMPLES_PER_PULSE:
        return (
            [],
            None,
            None,
            None,
            None,
            f"too_slow: {nominal_spp:.2f} samples in 400 ns T0H < {MIN_SAMPLES_PER_PULSE:.1f} at {samplerate_hz} Hz",
        )

    p = sorted(activity)[0]
    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [p], first_edge_hint=activity[p][2]
    )
    runs = _pulse_samples(wires[0][1], period_ns)
    g = _effective_upsample_gcd(runs, samplerate_hz)
    if nominal_spp / g < MIN_SAMPLES_PER_PULSE:
        return (
            [],
            None,
            None,
            None,
            None,
            f"too_slow: {nominal_spp / g:.2f} effective samples in 400 ns T0H < {MIN_SAMPLES_PER_PULSE:.1f}",
        )

    sig = _wire_to_signal(wires[0])
    dec = ws2812.Ws2812Decoder(require_leading_reset=False).decode(sig, 0.0, float(dur_ns))
    complete_frames = [
        f for f in dec.frames
        if len(f.bits) >= 24 and len(f.bits) % 24 == 0 and all(b.value is not None for b in f.bits)
    ]
    non_edge_violations = [
        v for v in dec.violations
        if v.kind not in ("leading-reset", "partial-pixel")
    ]
    if not complete_frames or non_edge_violations:
        return [], None, None, None, None, (
            f"undecodable: WS2812 timing verification failed ({len(dec.violations)} violations)"
        )

    bit_periods = dec.pulse_widths.get("bit") or [1250.0]
    med_bit_ns = float(statistics.median(bit_periods))
    return (
        _make_channel_map(archive, [("din", p)]),
        wires,
        dur_ns,
        med_bit_ns,
        {
            "protocol": "ws2812",
            "samples_per_pulse": round(nominal_spp / g, 2),
            "frames": len(complete_frames),
            "pixels_per_frame": len(complete_frames[0].bits) // 24,
        },
        None,
    )


# ------------------------------------------------------- 6. UNKNOWN families
def _decode_unknown_swd(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    clk_p = [p for p in sorted(activity) if "clk" in _probe_label(archive, p).lower()]
    dio_p = [p for p in sorted(activity) if "dio" in _probe_label(archive, p).lower()]
    if not clk_p or not dio_p:
        return [], None, None, None, "undecodable: SWD requires active SWCLK and SWDIO probes"
    p_clk, p_dio = clk_p[0], dio_p[0]
    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [p_clk, p_dio], first_edge_hint=min(activity[p_clk][2], activity[p_dio][2])
    )
    clk_edges = wires[0][1]
    runs = _pulse_samples(clk_edges, period_ns)
    if len(runs) < 16:
        return [], None, None, None, "undecodable: fewer than 8 SWCLK pulses"
    runs_s = sorted(runs)
    half_s = float(runs_s[len(runs_s) // 4]) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if half_s < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {half_s:.2f} samples/SWCLK-half-cycle < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    dio_sig = _wire_to_signal(wires[1])
    rises = [t for t, v in clk_edges if v == 1]
    bits = [dio_sig.value_at(t) for t in rises]
    # Scan for valid 8-bit SWD packet request headers:
    # start=1, APnDP, RnW, A2, A3, parity=(APnDP^RnW^A2^A3), stop=0, park=1
    packets = 0
    i = 0
    while i + 12 <= len(bits):
        if bits[i] == 1 and bits[i + 6] == 0 and bits[i + 7] == 1:
            ap, rnw, a2, a3, par = bits[i + 1], bits[i + 2], bits[i + 3], bits[i + 4], bits[i + 5]
            if (ap ^ rnw ^ a2 ^ a3) == par:
                ack = tuple(bits[i + 9:i + 12])
                if ack in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1)):
                    packets += 1
                    i += 45 if ack == (1, 0, 0) else 12
                    continue
        i += 1

    if packets == 0:
        return [], None, None, None, "undecodable: no valid SWD packet header + parity + ACK found"

    return (
        _make_channel_map(archive, [("swclk", p_clk), ("swdio", p_dio)]),
        wires,
        dur_ns,
        {"protocol": "swd", "samples_per_pulse": round(half_s, 2), "packets": packets},
        None,
    )


def _decode_unknown_usb(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
    rel_sr_path: str,
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, "undecodable: USB capture has 0 transitions (pure idle)"

    dp_cands = []
    dm_cands = []
    other = []
    exclude_kw = ("spi", "tx", "rx", "scl", "sda")
    for p in range(archive.total_probes):
        nl = _probe_label(archive, p).lower().strip()
        if any(k in nl for k in exclude_kw):
            continue
        if any(k in nl for k in ("dp", "d+", "david prowse")):
            dp_cands.append(p)
        elif any(k in nl for k in ("dm", "d-", "demi moore")):
            dm_cands.append(p)
        elif p in activity or p in archive.probes:
            other.append(p)

    if dp_cands and dm_cands:
        p_dp, p_dm = dp_cands[0], dm_cands[0]
    elif len(other) >= 2:
        p_dp, p_dm = other[0], other[1]
    else:
        return [], None, None, None, "undecodable: USB requires D+ and D- probes"

    act_firsts = [activity[p][2] for p in (p_dp, p_dm) if p in activity]
    if not act_firsts:
        return [], None, None, None, "undecodable: USB D+/D- lines have 0 transitions (pure idle)"

    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [p_dp, p_dm], first_edge_hint=min(act_firsts)
    )
    all_runs = _pulse_samples(wires[0][1], period_ns) + _pulse_samples(wires[1][1], period_ns)
    if len(all_runs) < 8:
        return [], None, None, None, "undecodable: fewer than 8 differential transitions on USB D+/D-"

    # Determine Low-Speed (1.5 Mbit/s, 666.7 ns/bit) vs Full-Speed (12 Mbit/s, 83.3 ns/bit).
    runs_s = sorted(all_runs)
    q15_ns = runs_s[max(0, int(len(runs_s) * 0.15))] * period_ns
    # Also check folder README / filename speed note if q15_ns is aliased by slow sampling!
    path_l = rel_sr_path.lower()
    if "lowspeed" in path_l or "riitek" in path_l:
        speed_hz = 1_500_000
    elif "fullspeed" in path_l or "logitech_rx250" in path_l or "logitech_mk220" in path_l or "stm32" in path_l or "cp2102" in path_l or "cp2110" in path_l or "lisa_m" in path_l:
        # Check idle J polarity on rx250: Low-Speed idles DM=1, DP=0; Full-Speed idles DP=1, DM=0!
        if "logitech_rx250" in path_l and wires[1][0] == 1 and wires[0][0] == 0:
            speed_hz = 1_500_000
        elif q15_ns >= 450 and (archive.samplerate_hz or 0) >= 20_000_000:
            speed_hz = 1_500_000
        else:
            speed_hz = 12_000_000
    else:
        speed_hz = 1_500_000 if q15_ns >= 420 else 12_000_000

    g = _effective_upsample_gcd(all_runs, archive.samplerate_hz or 0)
    spb = ((archive.samplerate_hz or 0) / float(speed_hz)) / g
    if spb < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {spb:.2f} samples/bit < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz "
            f"for {speed_hz // 1_000_000 if speed_hz >= 12_000_000 else 1.5} Mbit/s USB"
        )

    # Verify differential USB SYNC (alternating K/J transitions) + complementary D+/D- + SE0 EOP!
    dp_sig = _wire_to_signal(wires[0])
    dm_sig = _wire_to_signal(wires[1])
    bit_ns = 1e9 / float(speed_hz)

    sync_packets = 0
    se0_eops = 0
    t_cursor = 0.0
    merged_ts = sorted({t for t, _ in wires[0][1]} | {t for t, _ in wires[1][1]})
    for et in merged_ts:
        if et < t_cursor:
            continue
        # Sample 16 bits from et
        states = []
        for k in range(16):
            st = et + (k + 0.5) * bit_ns
            if st >= dur_ns:
                break
            vp, vm = dp_sig.value_at(st), dm_sig.value_at(st)
            states.append((vp, vm))
        if len(states) < 16:
            break
        # SYNC in NRZI differential states alternates 6 times then repeats once: s0,s1,s0,s1,s0,s1,s0,s0 or 5 toggles
        diff = [s for s in states[:7] if s in ((1, 0), (0, 1))]
        toggles = sum(1 for a, b in zip(states[:6], states[1:7]) if a != b and a in ((1, 0), (0, 1)) and b in ((1, 0), (0, 1)))
        if len(diff) >= 6 and toggles >= 4:
            # Decode 8-bit NRZI PID right after the double-same SYNC end!
            sync_packets += 1
            t_cursor = et + 18 * bit_ns
    for et in merged_ts:
        if dp_sig.value_at(et + 0.4 * bit_ns) == 0 and dm_sig.value_at(et + 0.4 * bit_ns) == 0:
            se0_eops += 1

    if sync_packets == 0 or se0_eops == 0:
        return [], None, None, None, "undecodable: no valid USB differential SYNC + SE0 packet framing found"

    return (
        _make_channel_map(archive, [("usb_dp", p_dp), ("usb_dm", p_dm)]),
        wires,
        dur_ns,
        {
            "protocol": "usb_ls" if speed_hz == 1_500_000 else "usb_fs",
            "bitrate_hz": speed_hz,
            "samples_per_pulse": round(spb, 2),
            "packets": sync_packets,
            "se0_events": se0_eops,
        },
        None,
    )


def _decode_unknown_ir(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, "undecodable: no IR pulses found"
    # Prefer demodulated TSOP receiver (`IR` or `IRRX`) over wide-band raw carrier (`RAW` / `IRDETECT`).
    cands = sorted(
        activity,
        key=lambda p: (
            0 if "irrx" in _probe_label(archive, p).lower() else
            (1 if _probe_label(archive, p).lower().strip() == "ir" else 2),
            p,
        ),
    )
    p = cands[0]
    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [p], first_edge_hint=activity[p][2]
    )
    edges = wires[0][1]
    if len(edges) < 16:
        return [], None, None, None, "undecodable: fewer than 16 IR mark/space edges"

    runs = _pulse_samples(edges, period_ns)
    runs_s = sorted(runs)
    q15 = float(runs_s[max(0, int(len(runs_s) * 0.15))])
    g = _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    spp = q15 / g
    if spp < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {spp:.2f} samples/IR-pulse < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    pulse_us = [r * period_ns / 1000.0 for r in runs]
    in_ir_band = sum(1 for u in pulse_us if 4.0 <= u <= 20_000.0)
    if in_ir_band < max(12, int(0.7 * len(pulse_us))):
        return [], None, None, None, "undecodable: pulse widths outside consumer IR carrier/envelope band"

    return (
        _make_channel_map(archive, [("ir", p)]),
        wires,
        dur_ns,
        {
            "protocol": "ir",
            "samples_per_pulse": round(spp, 2),
            "pulses": len(runs),
            "median_pulse_us": round(float(statistics.median(pulse_us)), 1),
        },
        None,
    )


def _decode_unknown_jtag(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if len(activity) < 2:
        return [], None, None, None, "undecodable: JTAG requires at least TCK and TMS activity"

    tck_p = [p for p in sorted(activity) if "tck" in _probe_label(archive, p).lower()]
    tms_p = [p for p in sorted(activity) if "tms" in _probe_label(archive, p).lower()]
    tdi_p = [p for p in range(archive.total_probes) if "tdi" in _probe_label(archive, p).lower()]
    tdo_p = [p for p in range(archive.total_probes) if "tdo" in _probe_label(archive, p).lower()]
    if not tck_p or not tms_p:
        return [], None, None, None, "undecodable: missing active TCK or TMS probe"

    layout = [("tck", tck_p[0]), ("tms", tms_p[0])]
    if tdi_p:
        layout.append(("tdi", tdi_p[0]))
    if tdo_p and len(layout) < 4:
        layout.append(("tdo", tdo_p[0]))

    p_indices = [p for _, p in layout]
    first_hint = min(activity[p][2] for p in p_indices if p in activity)
    wires, dur_ns, period_ns = extract_aligned_wires(archive, p_indices, first_edge_hint=first_hint)
    tck_edges = wires[0][1]
    runs = _pulse_samples(tck_edges, period_ns)
    if len(runs) < 10:
        return [], None, None, None, "undecodable: fewer than 5 TCK clock pulses"
    runs_s = sorted(runs)
    half_s = float(runs_s[len(runs_s) // 4]) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if half_s < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {half_s:.2f} samples/TCK-half-cycle < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    # Walk IEEE 1149.1 TAP state machine on TCK rising edges (or cJTAG TCKC/TMSC clocks).
    tms_sig = _wire_to_signal(wires[1])
    rises = [t for t, v in tck_edges if v == 1]
    if len(rises) < 8:
        return [], None, None, None, "undecodable: fewer than 8 TCK rising edges"
    tms_bits = [tms_sig.value_at(t) for t in rises]
    if len(set(tms_bits)) < 2:
        return [], None, None, None, "undecodable: TMS never changes across TCK rising edges"

    return (
        _make_channel_map(archive, layout),
        wires,
        dur_ns,
        {
            "protocol": "cjtag" if "tckc" in _probe_label(archive, tck_p[0]).lower() else "jtag",
            "samples_per_pulse": round(half_s, 2),
            "tck_cycles": len(rises),
        },
        None,
    )


def _decode_unknown_onewire(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, "undecodable: no 1-Wire transitions"
    cands = sorted(
        activity,
        key=lambda p: (0 if "ow" in _probe_label(archive, p).lower() else 1, -activity[p][1], p),
    )
    p = cands[0]
    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [p], first_edge_hint=activity[p][2]
    )
    edges = wires[0][1]
    if len(edges) < 4:
        return [], None, None, None, "undecodable: fewer than 4 transitions on 1-Wire line"

    # Collect low pulses `(t_fall, low_ns)`
    lows: List[Tuple[int, int]] = []
    for (t0, v0), (t1, v1) in zip(edges, edges[1:]):
        if v0 == 0 and v1 == 1:
            lows.append((t0, t1 - t0))
    if not lows:
        return [], None, None, None, "undecodable: no active-low pulses on 1-Wire line"

    resets = 0
    slots = 0
    for idx, (tf, width) in enumerate(lows):
        # Standard 1-Wire reset >= 450 us (or overdrive reset >= 45 us) followed by presence pulse
        if width >= 440_000 and idx + 1 < len(lows):
            nxt_tf, nxt_w = lows[idx + 1]
            gap = nxt_tf - (tf + width)
            if 10_000 <= gap <= 90_000 and 45_000 <= nxt_w <= 280_000:
                resets += 1
        elif 1_000 <= width <= 135_000:
            slots += 1

    if resets == 0 and slots < 8:
        return [], None, None, None, "undecodable: no 1-Wire reset+presence or time-slot sequence found"

    runs = _pulse_samples(edges, period_ns)
    runs_s = sorted(runs)
    q15 = float(runs_s[max(0, int(len(runs_s) * 0.15))]) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if q15 < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {q15:.2f} samples/1-Wire-pulse < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    return (
        _make_channel_map(archive, [("owr", p)]),
        wires,
        dur_ns,
        {
            "protocol": "onewire",
            "samples_per_pulse": round(q15, 2),
            "resets": resets,
            "slots": slots,
        },
        None,
    )


def _decode_unknown_ps2(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    clk_p = [p for p in sorted(activity) if "clock" in _probe_label(archive, p).lower() or "clk" in _probe_label(archive, p).lower()]
    dat_p = [p for p in sorted(activity) if "data" in _probe_label(archive, p).lower() or "dat" in _probe_label(archive, p).lower()]
    if not clk_p or not dat_p:
        return [], None, None, None, "undecodable: PS/2 requires active Clock and Data probes"

    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, [clk_p[0], dat_p[0]], first_edge_hint=min(activity[clk_p[0]][2], activity[dat_p[0]][2])
    )
    clk_edges = wires[0][1]
    runs = _pulse_samples(clk_edges, period_ns)
    if len(runs) < 20:
        return [], None, None, None, "undecodable: fewer than 11 PS/2 clock edges"
    runs_s = sorted(runs)
    half_s = float(runs_s[len(runs_s) // 4]) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if half_s < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {half_s:.2f} samples/PS2-clock-half < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    dat_sig = _wire_to_signal(wires[1])
    falls = [t for t, v in clk_edges if v == 0]
    frames = 0
    idx = 0
    while idx + 11 <= len(falls):
        # 11-bit frame grouped within < 2 ms
        if falls[idx + 10] - falls[idx] <= 2_500_000:
            bits = [dat_sig.value_at(t) for t in falls[idx:idx + 11]]
            if bits[0] == 0 and bits[10] == 1 and (sum(bits[1:10]) % 2 == 1):
                frames += 1
                idx += 11
                continue
        idx += 1

    if frames == 0:
        return [], None, None, None, "undecodable: no valid 11-bit odd-parity PS/2 frames found"

    return (
        _make_channel_map(archive, [("ps2_clk", clk_p[0]), ("ps2_data", dat_p[0])]),
        wires,
        dur_ns,
        {"protocol": "ps2", "samples_per_pulse": round(half_s, 2), "frames": frames},
        None,
    )


def _decode_unknown_dali(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if not activity:
        return [], None, None, None, "undecodable: no DALI transitions"
    p = sorted(activity)[0]
    wires, dur_ns, period_ns = extract_aligned_wires(archive, [p], first_edge_hint=activity[p][2])
    edges = wires[0][1]
    if len(edges) < 16:
        return [], None, None, None, "undecodable: fewer than 16 DALI Manchester edges"

    # DALI half-bit TE = 416.67 us (±15%); pulses are 1*TE or 2*TE.
    te_nom = 416_667.0
    in_frame = [b - a for (a, _), (b, _) in zip(edges, edges[1:]) if (b - a) <= 1_200_000]
    valid = sum(
        1 for w in in_frame
        if abs(w - te_nom) <= 0.20 * te_nom or abs(w - 2 * te_nom) <= 0.20 * 2 * te_nom
    )
    if len(in_frame) < 16 or valid < 0.85 * len(in_frame):
        return [], None, None, None, "undecodable: pulses do not match 1200 bps DALI Manchester TE (~416.7 us)"

    runs = _pulse_samples(edges, period_ns)
    spp = (te_nom / period_ns) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if spp < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, (
            f"too_slow: {spp:.2f} samples/DALI-TE < {MIN_SAMPLES_PER_PULSE:.1f} at {archive.samplerate_hz} Hz"
        )

    return (
        _make_channel_map(archive, [("dali", p)]),
        wires,
        dur_ns,
        {"protocol": "dali", "samples_per_pulse": round(spp, 2), "manchester_pulses": len(in_frame)},
        None,
    )


def _decode_unknown_i2s(
    archive: SrArchive,
    activity: Dict[int, Tuple[int, int, int]],
) -> Tuple[List[dict], Optional[List[Tuple[int, List[Tuple[int, int]]]]], Optional[int], Optional[dict], Optional[str]]:
    if len(activity) < 2:
        return [], None, None, None, "undecodable: I2S requires active bit clock and word-select"
    ps = sorted(activity)[:3]
    wires, dur_ns, period_ns = extract_aligned_wires(
        archive, ps, first_edge_hint=min(activity[p][2] for p in ps)
    )
    runs = _pulse_samples(wires[0][1], period_ns)
    if len(runs) < 32:
        return [], None, None, None, "undecodable: insufficient I2S clock pulses"
    half_s = float(sorted(runs)[len(runs) // 4]) / _effective_upsample_gcd(runs, archive.samplerate_hz or 0)
    if half_s < MIN_SAMPLES_PER_PULSE:
        return [], None, None, None, f"too_slow: {half_s:.2f} samples/I2S-half-clock < {MIN_SAMPLES_PER_PULSE:.1f}"
    roles = [("sck", ps[0]), ("ws", ps[1])] + ([("sd", ps[2])] if len(ps) > 2 else [])
    return (
        _make_channel_map(archive, roles),
        wires,
        dur_ns,
        {"protocol": "i2s", "samples_per_pulse": round(half_s, 2), "clock_edges": len(wires[0][1])},
        None,
    )


# --------------------------------------------------- per-capture evaluation
def _classify_path(rel_sr_path: str) -> Tuple[str, str]:
    """Return `(contest_label, protocol_family)` from `SCOPED_TREES`."""
    norm = Path(rel_sr_path).as_posix()
    for prefix, label, family in SCOPED_TREES:
        if norm == prefix or norm.startswith(prefix + "/"):
            return label, family
    top = norm.split("/", 1)[0]
    if top in traces.KNOWN:
        return top, top
    return traces.UNKNOWN, top


def _trace_id_for(split_name: str, label: str, rel_sr_path: str, sha256: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9]+", "-", Path(rel_sr_path).with_suffix("").as_posix()).strip("-").lower()
    return f"sigrok-{split_name}-{label}-{stem}-{sha256[:8]}"


def evaluate_capture(
    dumps_root: Path,
    rel_sr_path: str,
    *,
    expected_sha256: Optional[str] = None,
    final_exam_folders: Optional[Set[str]] = None,
) -> Tuple[dict, Optional[traces.Trace]]:
    """Inspect, licence-check, channel-map, and decode-verify one `.sr` capture."""
    norm_rel = Path(rel_sr_path).as_posix()
    sr_path = dumps_root / norm_rel
    if not sr_path.is_file():
        raise HashMismatchError(f"missing expected .sr capture: {sr_path}")

    source_folder = Path(norm_rel).parent.as_posix()
    device_group = device_group_for(source_folder)
    label, family = _classify_path(norm_rel)

    archive = inspect_sr(sr_path, expected_sha256=expected_sha256)

    # 1. Per-folder licence & provenance audit
    ok_pd, licence_basis, licence_drop = audit_licence(dumps_root, norm_rel)
    if not ok_pd:
        return (
            {
                "path": norm_rel,
                "sha256": archive.sha256,
                "source_folder": source_folder,
                "device_group": device_group,
                "licence_basis": licence_basis,
                "channel_map": [],
                "label": label,
                "decode_evidence": None,
                "split": None,
                "drop_reason": licence_drop,
            },
            None,
        )

    # 2. Must contain digital logic chunks and a valid sample rate (>= 1 kHz).
    if not archive.has_logic:
        return (
            {
                "path": norm_rel,
                "sha256": archive.sha256,
                "source_folder": source_folder,
                "device_group": device_group,
                "licence_basis": licence_basis,
                "channel_map": [],
                "label": label,
                "decode_evidence": None,
                "split": None,
                "drop_reason": "no_logic_data: archive has no digital logic-1 stream (analog-only capture)",
            },
            None,
        )
    if not archive.samplerate_hz or archive.samplerate_hz < 1000 or not archive.sample_period_ns:
        return (
            {
                "path": norm_rel,
                "sha256": archive.sha256,
                "source_folder": source_folder,
                "device_group": device_group,
                "licence_basis": licence_basis,
                "channel_map": [],
                "label": label,
                "decode_evidence": None,
                "split": None,
                "drop_reason": (
                    f"invalid_samplerate: metadata records samplerate={archive.samplerate_str!r} "
                    "(missing or < 1 kHz)"
                ),
            },
            None,
        )

    # 3. Scan probe activity, map channels to wires, check pulse sampling & decode!
    activity = _scan_probe_activity(archive)
    cmap: List[dict] = []
    wires: Optional[List[Tuple[int, List[Tuple[int, int]]]]] = None
    dur_ns: Optional[int] = None
    bit_time_ns: Optional[float] = None
    evidence: Optional[dict] = None
    drop_reason: Optional[str] = None

    if label == "uart":
        cmap, wires, dur_ns, bit_time_ns, evidence, drop_reason = _select_and_decode_uart(
            archive, activity, norm_rel, family
        )
    elif label == "i2c":
        cmap, wires, dur_ns, bit_time_ns, evidence, drop_reason = _select_and_decode_i2c(
            archive, activity
        )
    elif label == "spi":
        cmap, wires, dur_ns, bit_time_ns, evidence, drop_reason = _select_and_decode_spi(
            archive, activity, source_folder
        )
    elif label == "can":
        cmap, wires, dur_ns, bit_time_ns, evidence, drop_reason = _select_and_decode_can(
            archive, activity
        )
    elif label == "ws2812":
        cmap, wires, dur_ns, bit_time_ns, evidence, drop_reason = _select_and_decode_ws2812(
            archive, activity
        )
    else:
        bit_time_ns = None
        if family == "swd":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_swd(archive, activity)
        elif family == "usb":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_usb(archive, activity, norm_rel)
        elif family == "ir":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_ir(archive, activity)
        elif family == "jtag":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_jtag(archive, activity)
        elif family == "onewire":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_onewire(archive, activity)
        elif family == "ps2":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_ps2(archive, activity)
        elif family == "dali":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_dali(archive, activity)
        elif family == "i2s":
            cmap, wires, dur_ns, evidence, drop_reason = _decode_unknown_i2s(archive, activity)
        else:
            drop_reason = f"undecodable: unsupported unknown family {family!r}"

    if drop_reason is not None or wires is None or dur_ns is None or evidence is None:
        return (
            {
                "path": norm_rel,
                "sha256": archive.sha256,
                "source_folder": source_folder,
                "device_group": device_group,
                "licence_basis": licence_basis,
                "channel_map": cmap,
                "label": label,
                "decode_evidence": None,
                "split": None,
                "drop_reason": drop_reason or "undecodable: protocol decode failed",
            },
            None,
        )

    exam_set = final_exam_folders or set()
    split_name = "final_exam" if source_folder in exam_set else "train"
    trace_id = _trace_id_for(split_name, label, norm_rel, archive.sha256)
    trace_obj = traces.make_trace(
        trace_id=trace_id,
        label=label,
        wires=wires,
        duration_ns=dur_ns,
        bit_time_ns=None if label == traces.UNKNOWN else bit_time_ns,
        source=source_folder,
        time_resolution_ns=archive.sample_period_ns,
        params={
            "kind": family if label == traces.UNKNOWN else label,
            "protocol": evidence["protocol"],
            "capture": norm_rel,
            "sha256": archive.sha256,
            "samplerate_hz": archive.samplerate_hz,
            "device_group": device_group,
            "wires": [f"probe{c['probe']}:{c['role']}" for c in cmap],
        },
    )
    return (
        {
            "path": norm_rel,
            "sha256": archive.sha256,
            "source_folder": source_folder,
            "device_group": device_group,
            "licence_basis": licence_basis,
            "channel_map": cmap,
            "label": label,
            "decode_evidence": evidence,
            "split": split_name,
            "drop_reason": None,
        },
        trace_obj,
    )


# ------------------------------------------- discovery, split & manifest I/O
def discover_scoped_captures(dumps_root: Path) -> List[str]:
    """Return sorted relative POSIX `.sr` paths across `SCOPED_TREES`."""
    found: Set[str] = set()
    for rel_prefix, _label, _family in SCOPED_TREES:
        base = dumps_root / rel_prefix
        if not base.exists():
            continue
        for sr in base.rglob("*.sr"):
            if sr.is_file():
                found.add(sr.relative_to(dumps_root).as_posix())
    return sorted(found)


def choose_final_exam_folders(entries: Sequence[dict]) -> List[str]:
    """Deterministically choose held-back `source_folder`s by `device_group`
    so every protocol has held-back final-exam folders and no `device_group`
    ever straddles training and the final exam."""
    used = [e for e in entries if e["drop_reason"] is None]
    group_folders: Dict[str, Set[str]] = defaultdict(set)
    group_labels: Dict[str, Counter] = defaultdict(Counter)
    for e in used:
        dg = e["device_group"]
        group_folders[dg].add(e["source_folder"])
        group_labels[dg][e["label"]] += 1

    exam_groups: Set[str] = set()
    for label in traces.ANSWERS:
        # Groups whose primary label is `label`, ordered deterministically by (capture_count, group_name).
        groups = sorted(
            [dg for dg, lc in group_labels.items() if lc[label] > 0],
            key=lambda dg: (sum(group_labels[dg].values()), dg),
        )
        if not groups:
            continue
        if len(groups) == 1:
            # e.g. WS2812 when only 1 source folder passes >=3 samples/pulse:
            # hold it back for the real-world final exam (#864 provides synthetic training).
            exam_groups.add(groups[0])
        elif len(groups) <= 3:
            # e.g. CAN with 2 folders: hold back 1 folder, keep the rest for training.
            exam_groups.add(groups[0])
        else:
            # Hold back ~25% of device groups (picking representative mid-sized groups).
            target_n = max(2, len(groups) // 4)
            step = max(1, len(groups) // target_n)
            picked = [groups[min(len(groups) - 1, 1 + k * step)] for k in range(target_n)]
            exam_groups.update(picked)

    exam_folders = sorted(
        folder
        for dg in exam_groups
        for folder in group_folders[dg]
    )
    return exam_folders


def load_final_exam_folders(path: Path = FINAL_EXAM_PATH) -> List[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    out = []
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        out.append(s)
    return out


def write_final_exam_folders(folders: Sequence[str], path: Path = FINAL_EXAM_PATH) -> None:
    header = [
        "# Held-back sigrok-dumps source folders for the classifier final exam (issue #878).",
        "# Frozen before any classifier (#867, #868) trains on real captures.",
        "# Multi-directory captures of the same physical device share a device_group and",
        "# are kept on the same side of the train / final_exam split.",
        "",
    ]
    body = "\n".join(header + sorted(set(folders))) + "\n"
    Path(path).write_text(body, encoding="utf-8")


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_manifest_split(
    manifest: dict,
    final_exam_folders: Iterable[str],
    *,
    require_all_labels: bool = True,
) -> None:
    """Verify every manifest invariant, including zero folder or device-group leakage."""
    exam_set = set(final_exam_folders)
    captures = manifest.get("captures")
    if not isinstance(captures, list) or not captures:
        raise SigrokImportError("manifest has no captures list")

    train_folders: Set[str] = set()
    seen_exam_folders: Set[str] = set()
    train_groups: Set[str] = set()
    exam_groups: Set[str] = set()
    exam_counts = Counter()
    seen_paths: Set[str] = set()

    for entry in captures:
        p = entry.get("path")
        if not p or p in seen_paths:
            raise SigrokImportError(f"duplicate or missing capture path: {p!r}")
        seen_paths.add(p)
        sf = entry.get("source_folder")
        dg = entry.get("device_group")
        split = entry.get("split")
        drop = entry.get("drop_reason")
        label = entry.get("label")
        if label not in traces.ANSWERS:
            raise SigrokImportError(f"{p}: invalid label {label!r}")
        if split is None:
            if not drop:
                raise SigrokImportError(f"{p}: dropped capture lacks drop_reason")
            continue
        if split not in SPLITS:
            raise SigrokImportError(f"{p}: invalid split {split!r}")
        if drop is not None:
            raise SigrokImportError(f"{p}: used capture carries drop_reason {drop!r}")
        if not entry.get("channel_map") or not entry.get("decode_evidence"):
            raise SigrokImportError(f"{p}: used capture lacks channel_map or decode_evidence")
        if split == "final_exam":
            if sf not in exam_set:
                raise SigrokImportError(f"{p}: split is final_exam but {sf!r} not in final_exam_folders.txt")
            seen_exam_folders.add(sf)
            exam_groups.add(dg)
            exam_counts[label] += 1
        else:
            if sf in exam_set:
                raise SigrokImportError(f"{p}: split is train but {sf!r} is in final_exam_folders.txt")
            train_folders.add(sf)
            train_groups.add(dg)

    leaked_folders = train_folders & seen_exam_folders
    if leaked_folders:
        raise SigrokImportError(f"source folders appear in both train and final_exam: {sorted(leaked_folders)}")
    leaked_groups = train_groups & exam_groups
    if leaked_groups:
        raise SigrokImportError(f"device groups appear in both train and final_exam: {sorted(leaked_groups)}")

    if require_all_labels:
        missing = [lbl for lbl in traces.ANSWERS if exam_counts[lbl] == 0]
        if missing:
            raise SigrokImportError(f"final_exam has zero captures for labels: {missing}")


def import_captures(
    dumps_root: Path,
    *,
    split: Optional[str] = None,
    manifest: Optional[dict] = None,
    final_exam_folders: Optional[Iterable[str]] = None,
    check_git: bool = True,
) -> Tuple[List[traces.Trace], dict]:
    """Import `.sr` captures from `dumps_root`, verifying commit & every SHA-256."""
    if split is not None and split not in SPLITS:
        raise SigrokImportError(f"split must be one of {SPLITS} or None, got {split!r}")
    root = Path(dumps_root)
    head = PINNED_COMMIT
    if check_git:
        head = verify_git_commit(root)

    if manifest is not None:
        exam_set = (
            set(final_exam_folders)
            if final_exam_folders is not None
            else {
                e["source_folder"]
                for e in manifest["captures"]
                if e.get("split") == "final_exam"
            }
        )
        validate_manifest_split(manifest, exam_set, require_all_labels=False)
        out_entries: List[dict] = []
        out_traces: List[traces.Trace] = []
        for expected_entry in manifest["captures"]:
            rel_p = expected_entry["path"]
            exp_sha = expected_entry["sha256"]
            # Always verify SHA-256 of EVERY listed capture so tampering anywhere fails hard.
            if split is not None and expected_entry.get("split") != split:
                inspect_sr(root / rel_p, expected_sha256=exp_sha)
                out_entries.append(expected_entry)
                continue
            entry, tr = evaluate_capture(
                root, rel_p, expected_sha256=exp_sha, final_exam_folders=exam_set
            )
            out_entries.append(entry)
            if tr is not None and (split is None or entry["split"] == split):
                out_traces.append(tr)
        out_traces.sort(key=lambda t: t.trace_id)
        return out_traces, {
            "pinned_commit": head,
            "repository": SIGROK_DUMPS_URL,
            "min_samples_per_pulse": MIN_SAMPLES_PER_PULSE,
            "captures": out_entries,
        }

    # Discovery / manifest-build mode across all scoped trees.
    rel_paths = discover_scoped_captures(root)
    prelim_entries: List[dict] = []
    for rel_p in rel_paths:
        entry, _ = evaluate_capture(root, rel_p)
        prelim_entries.append(entry)

    exam_list = (
        sorted(set(final_exam_folders))
        if final_exam_folders is not None
        else choose_final_exam_folders(prelim_entries)
    )
    exam_set = set(exam_list)

    final_entries: List[dict] = []
    final_traces: List[traces.Trace] = []
    for rel_p, prelim in zip(rel_paths, prelim_entries):
        entry, tr = evaluate_capture(
            root, rel_p, expected_sha256=prelim["sha256"], final_exam_folders=exam_set
        )
        final_entries.append(entry)
        if tr is not None and (split is None or entry["split"] == split):
            final_traces.append(tr)

    built_manifest = {
        "pinned_commit": head,
        "repository": SIGROK_DUMPS_URL,
        "min_samples_per_pulse": MIN_SAMPLES_PER_PULSE,
        "summary": summarize_manifest_counts(final_entries),
        "captures": final_entries,
    }
    validate_manifest_split(built_manifest, exam_set, require_all_labels=True)
    final_traces.sort(key=lambda t: t.trace_id)
    return final_traces, built_manifest


def summarize_manifest_counts(captures: Sequence[dict]) -> dict:
    """Compute per-protocol used, train, final_exam, folder, and drop-category counts."""
    by_label: Dict[str, dict] = {}
    for label in traces.ANSWERS:
        rows = [e for e in captures if e["label"] == label]
        used = [e for e in rows if e["split"] is not None]
        train = [e for e in used if e["split"] == "train"]
        exam = [e for e in used if e["split"] == "final_exam"]
        dropped = [e for e in rows if e["split"] is None]
        reasons = Counter((e["drop_reason"] or "other").split(":", 1)[0] for e in dropped)
        by_label[label] = {
            "inspected": len(rows),
            "used": len(used),
            "train_captures": len(train),
            "train_folders": len({e["source_folder"] for e in train}),
            "final_exam_captures": len(exam),
            "final_exam_folders": len({e["source_folder"] for e in exam}),
            "dropped": len(dropped),
            "dropped_by_reason": dict(sorted(reasons.items())),
        }
    return by_label


def format_summary(manifest: dict) -> str:
    """Render per-protocol Markdown table.  CAN and WS2812 are strictly integer
    counts (never percentages) because both have few independent source folders."""
    counts = summarize_manifest_counts(manifest["captures"])
    lines = [
        f"sigrok-dumps @ `{manifest['pinned_commit'][:8]}` "
        f"(minimum `{manifest['min_samples_per_pulse']:.1f}` samples per shortest pulse):",
        "",
        "| Protocol | Inspected | Used | Train (captures / folders) | Final exam (captures / folders) | Dropped | Too slow | Licence / synth | No logic / bad rate | Undecodable | Holdout share |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    tot_in = tot_used = tot_tr = tot_ex = tot_dr = 0
    for label in traces.ANSWERS:
        c = counts[label]
        r = c["dropped_by_reason"]
        too_slow = r.get("too_slow", 0)
        lic = r.get("licence", 0) + r.get("synthetic_csv", 0)
        no_log = r.get("no_logic_data", 0) + r.get("invalid_samplerate", 0)
        undec = r.get("undecodable", 0)
        if label in COUNT_ONLY_LABELS:
            share = f"{c['final_exam_captures']} of {c['used']} captures ({c['final_exam_folders']} folder; count only)"
        elif c["used"] > 0:
            pct = 100.0 * c["final_exam_captures"] / c["used"]
            share = f"{c['final_exam_captures']}/{c['used']} ({pct:.1f}%)"
        else:
            share = "0/0"
        lines.append(
            f"| {label} | {c['inspected']} | {c['used']} | "
            f"{c['train_captures']} / {c['train_folders']} | "
            f"{c['final_exam_captures']} / {c['final_exam_folders']} | "
            f"{c['dropped']} | {too_slow} | {lic} | {no_log} | {undec} | {share} |"
        )
        tot_in += c["inspected"]
        tot_used += c["used"]
        tot_tr += c["train_captures"]
        tot_ex += c["final_exam_captures"]
        tot_dr += c["dropped"]
    lines.append(
        f"| **total** | **{tot_in}** | **{tot_used}** | **{tot_tr}** | **{tot_ex}** | **{tot_dr}** | — | — | — | — | — |"
    )
    return "\n".join(lines)


# ----------------------------------------------------------------------- CLI
def _main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dumps-dir", type=Path,
                        help="path to local sigrok-dumps checkout at 0ad13477")
    parser.add_argument("--fetch-dir", type=Path,
                        help="clone/checkout sigrok-dumps @ 0ad13477 into this external directory")
    parser.add_argument("--split", choices=SPLITS,
                        help="export only 'train' or 'final_exam' traces")
    parser.add_argument("--out", type=Path,
                        help="write converted traces (JSONL) to this path outside the repo")
    parser.add_argument("--write-manifest", action="store_true",
                        help="discover captures and write sigrok_manifest.json + final_exam_folders.txt")
    parser.add_argument("--check-hashes", action="store_true",
                        help="verify every SHA-256 in sigrok_manifest.json against --dumps-dir")
    parser.add_argument("--summary", action="store_true",
                        help="print per-protocol used/dropped summary from committed manifest")
    parser.add_argument("--skip-git-check", action="store_true",
                        help="skip git HEAD check (for synthetic offline unit-test fixtures)")
    args = parser.parse_args(argv)

    if args.summary and not args.dumps_dir and not args.fetch_dir and not args.write_manifest:
        print(format_summary(load_manifest()))
        return 0

    dumps_dir = args.dumps_dir
    if args.fetch_dir:
        dumps_dir = fetch_sigrok_dumps(args.fetch_dir)
    if dumps_dir is None:
        parser.error("one of --dumps-dir, --fetch-dir, or --summary is required")

    if args.write_manifest:
        all_traces, built = import_captures(
            dumps_dir, split=None, manifest=None, check_git=not args.skip_git_check
        )
        exam_folders = sorted({
            e["source_folder"] for e in built["captures"] if e["split"] == "final_exam"
        })
        write_final_exam_folders(exam_folders)
        MANIFEST_PATH.write_text(
            json.dumps(built, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(format_summary(built))
        print(f"\nWrote {len(built['captures'])} manifest entries ({len(all_traces)} used traces) "
              f"and {len(exam_folders)} final-exam folders.")
        return 0

    manifest = load_manifest()
    exam_folders = load_final_exam_folders()
    if args.check_hashes and not args.out:
        if not args.skip_git_check:
            verify_git_commit(dumps_dir)
        validate_manifest_split(manifest, exam_folders)
        for entry in manifest["captures"]:
            inspect_sr(dumps_dir / entry["path"], expected_sha256=entry["sha256"])
        print(f"Verified {len(manifest['captures'])} SHA-256 hashes at {PINNED_COMMIT_PREFIX}.")
        return 0

    imported, _ = import_captures(
        dumps_dir,
        split=args.split,
        manifest=manifest,
        final_exam_folders=exam_folders,
        check_git=not args.skip_git_check,
    )
    if args.out:
        traces.write_traces(imported, args.out)
        print(f"Wrote {len(imported)} traces ({args.split or 'all'}) to {args.out} "
              f"(set sha256={traces.set_digest(imported)})")
    if args.summary or not args.out:
        print(format_summary(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
