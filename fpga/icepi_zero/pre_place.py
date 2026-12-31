# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
#
# Physical EBR floorplan for `icepi_zero_top` on `LFE5U-25F-6BG256C` (`nextpnr-ecp5 --pre-place`).
#
# Keep all 17 wrapper EBRs (8 flash, 4 staging, 5 trace) in the east wing.
# The four program SRAMs, shared buffer and boot ROM need short routes to
# the engines. Their synchronous outputs feed the next address in one cycle.

_ctx = globals()["ctx"]
_PlaceStrength = globals()["PlaceStrength"]

sites = {}
east_bels = []
for bel in _ctx.getBels():
    if str(_ctx.getBelType(bel)) == "DP16KD":
        loc = _ctx.getBelLocation(bel)
        sites[loc.x, loc.y] = bel
        if loc.x >= 46:
            east_bels.append((loc.x, loc.y, loc.z, bel))

# Place from East-most (`X = 66` inward toward `X = 46`) across `Y = 37` and `Y = 25`.
east_bels.sort(key=lambda item: (-item[0], -item[1], item[2]))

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

# Reserve one distinct EBR per memory, with room around the program banks
# for each engine's decode. Keep the boot ROM close to the supervisor.
dut_sites = {
    "u_prog_mem": (35, 25),
    "u_eng1_pm": (33, 37),
    "u_eng2_pm": (39, 37),
    "u_eng3_pm": (24, 25),
    "u_ext": (28, 37),
    "u_boot_rom": (33, 25),
}
for name, site in dut_sites.items():
    matches = [kv.second for kv in memories if name in str(kv.first)]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one DP16KD for {name}, found {len(matches)}")
    _ctx.bindBel(sites[site], matches[0], _PlaceStrength.STRENGTH_FIXED)
