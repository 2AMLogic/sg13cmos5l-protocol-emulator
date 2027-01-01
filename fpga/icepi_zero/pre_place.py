# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
#
# Physical EBR floorplan for `icepi_zero_top` on `LFE5U-25F-6BG256C` (`nextpnr-ecp5 --pre-place`).
#
# Why this exists:
#   The unmodified 4-engine ASIC DUT (`u_dut`: 1 boot ROM + 4 engines + 2 shared
#   buffer SRAMs = 7 EBRs) and all 38 40-pin header / clock I/O pads sit in the West
#   half of the `LFE5U-25F` die (`X <= 44`), whereas the FPGA bench wrapper adds 17
#   non-timing-critical support EBRs (`8` in `u_spi_flash_bram` for the 16 KiB SPI flash
#   responder + `9` in `u_host_bridge` for program staging and RLE trace capture).
#
#   Without floorplanning, the analytical placer scatters wrapper EBRs into the West EBR
#   slots (`X = 4..39`), wedging apart `u_dut`'s `u_boot_rom` -> `u_sram` critical path
#   (~49.3 MHz). Pinning the 17 wrapper EBRs into the East EBR wing (`X >= 46` across
#   `Y = 25` and `Y = 37`, 20 sites available), anchoring `u_dut`'s 7 memories in the
#   West wing (`X = 19, 28, 33, 35`), and keeping each engine's unique `AD*` address
#   cone within a local rectangular region around its EBR closes >50.7 MHz on the full
#   DR 0039 4-engine + 2-buffer (`24` DP16KD) design with `src/` and `rtl/` untouched.

_ctx = globals()["ctx"]
_PlaceStrength = globals()["PlaceStrength"]

sites = {}
east_bels = []
west_sites = {}
for bel in _ctx.getBels():
    if str(_ctx.getBelType(bel)) == "DP16KD":
        loc = _ctx.getBelLocation(bel)
        sites[loc.x, loc.y] = bel
        if loc.x >= 46:
            east_bels.append((loc.x, loc.y, loc.z, bel))
        else:
            west_sites[(loc.x, loc.y)] = bel

# Place from East-most (`X = 66` inward toward `X = 46`) across `Y = 37` and `Y = 25`.
east_bels.sort(key=lambda item: (-item[0], -item[1], item[2]))

dut_anchors = {
    "u_prog_mem": (35, 25),
    "u_eng1_pm": (35, 37),
    "u_eng2_pm": (19, 25),
    "u_eng3_pm": (19, 37),
    "u_boot_rom": (33, 25),
    "u_ext.u_sram_b": (28, 25),
    "u_ext.u_sram": (28, 37),
}
ordered_dut_keys = (
    "u_ext.u_sram_b",
    "u_ext.u_sram",
    "u_prog_mem",
    "u_eng1_pm",
    "u_eng2_pm",
    "u_eng3_pm",
    "u_boot_rom",
)
dut_memories = {}

wrap_idx = 0
memories = [kv for kv in _ctx.cells if str(kv.second.type) == "DP16KD"]
for kv in sorted(memories, key=lambda item: str(item.first)):
    cname = str(kv.first)
    cell = kv.second
    if "u_spi_flash_bram" in cname or "u_host_bridge" in cname:
        if wrap_idx >= len(east_bels):
            raise RuntimeError(
                f"Wrapper DP16KD count ({wrap_idx + 1}) exceeds East-wing capacity ({len(east_bels)})"
            )
        _ctx.bindBel(east_bels[wrap_idx][3], cell, _PlaceStrength.STRENGTH_FIXED)
        wrap_idx += 1
    elif "u_dut" in cname:
        for dkey in ordered_dut_keys:
            if dkey in cname:
                if dkey in dut_memories:
                    raise RuntimeError(f"Duplicate u_dut DP16KD match for {dkey}: {cname}")
                dut_memories[dkey] = cell
                _ctx.bindBel(west_sites[dut_anchors[dkey]], cell, _PlaceStrength.STRENGTH_FIXED)
                break


def _cell_inputs(c, addr_only=False):
    for pkv in c.ports:
        pname = str(pkv.first)
        p = pkv.second
        if str(p.type).endswith("PORT_IN") and (not addr_only or pname.startswith("AD")):
            if p.net is not None and p.net.driver.cell is not None:
                yield p.net.driver.cell


comb_owners = {}
engine_keys = tuple(k for k in ("u_prog_mem", "u_eng1_pm", "u_eng2_pm", "u_eng3_pm") if k in dut_memories)
for ekey in engine_keys:
    roots = {str(dut_memories[ekey].name)}
    if ekey == "u_prog_mem" and "u_boot_rom" in dut_memories:
        roots.add(str(dut_memories["u_boot_rom"].name))
    cache = {}

    def _has_src(c, _roots=roots, _cache=cache):
        cn = str(c.name)
        if cn in _roots:
            return True
        if str(c.type) != "TRELLIS_COMB":
            return False
        if cn not in _cache:
            _cache[cn] = False
            paths = [_has_src(prev) for prev in _cell_inputs(c)]
            _cache[cn] = any(paths)
        return _cache[cn]

    for src in _cell_inputs(dut_memories[ekey], True):
        _has_src(src)
    for cn, ok in cache.items():
        if ok:
            comb_owners.setdefault(cn, set()).add(ekey)

unique_counts = {k: 0 for k in engine_keys}
for cname, ows in comb_owners.items():
    if len(ows) == 1:
        unique_counts[next(iter(ows))] += 1

for ekey in engine_keys:
    cnt = unique_counts[ekey]
    rad = 5 if cnt <= 510 else (6 if cnt <= 710 else (7 if cnt <= 960 else 8))
    ax, ay = dut_anchors[ekey]
    _ctx.createRectangularRegion(ekey, max(1, ax - rad), max(1, ay - rad), ax + rad, min(49, ay + rad))

for cname, ows in sorted(comb_owners.items()):
    if len(ows) == 1:
        _ctx.constrainCellToRegion(cname, next(iter(ows)))
