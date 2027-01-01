# One protocol engine at 60 MHz on IcePi Zero

This fixture clocks one unmodified `rtl/protocol_core.v` and the unmodified ICP2
`host_bridge.v` from the same ECP5 PLL. A 50 MHz board oscillator drives that
PLL at a 6/5 ratio. The bridge uses 60 clocks per UART bit at 1 Mbaud. Only the
oscillator (M1) and onboard USB UART RX/TX (K16/K15) reach package pins.
Virtual UIO6 goes to the bridge trace memory. No header pins drive an LED.

The FPGA replaces writable program memory with a fixed synchronous ROM
containing `pixel.asm`. The one-engine result applies to this image. It makes
no timing claim for the four-engine chip, the serial loader, or fabricated
silicon. Serial program staging cannot change the demonstration.

## Build and test offline

Run `./build.sh` with the OSS CAD Suite on PATH or installed under
`~/pdks/tools/oss-cad-suite`. The build assembles the ROM, simulates the
bridge and core together, synthesizes and routes for LFE5U-25F-6BG256C,
and checks port count, PLL ratio and routed clock timing before packing.
It uses seed 102. The final artifacts are `build/engine60.bit` and
`build/report.json`. The build and simulation run without board access.

Run `./test.sh` after assembly to repeat the UART simulation. It supplies
an ideal clock at the PLL output and checks every byte returned by ICP2.
The simulation writes `build/replies.hex`. This file is synthetic.
`python3 check.py` decodes it. The same checker accepts an independent
capture as concatenated hex or as raw bytes with `--binary FILE`.

## Capture contract

Send the following four requests to a freshly configured fixture, waiting
for each complete reply. The `packets()` helper in `check.py` builds them
using the existing host codec. Call `verify(replies)` with the concatenated
binary replies. It raises on any decoding or waveform failure.

| Operation | Request hex | Reply length |
|---|---|---:|
| PING | `a5 01` | 8 |
| Hold reset | `a5 40 01` | 3 |
| ROM EXEC, capture and hold reset afterward | `a5 20 0c 00 00 00 00 4e 20` | 7 |
| READ_TRACE, first 50 records | `a5 30 00 00 00 32` | 255 |

The EXEC flags select the ROM boot path with capture through edge 20,000.
The initial sample at edge zero gives 20,001 captured clocks. Successful
status is `0x12`. No program-memory CRC is requested. The READ_TRACE
response carries the normal ICP2 XOR checksum.

The first five clocks have all virtual pins low. UIO6 enables one clock
before the first data pulse. The 24 high times encode a single GRB pixel,
`35 35 35` in hex, most significant bit first. Successive rises must be
75 clocks apart. At 60 MHz this gives 800 kbit/s with 400 ns or 800 ns
high time (24 or 48 clocks). The program halts with the line low. The
capture includes over 300 µs of this reset interval.

The trace measures clock counts. The nominal physical rate follows from
the oscillator and PLL configuration. For a separate elapsed-time check,
[measure.py](measure.py) compares EXEC reply latency for 18,000,000 and
48,000,000 clocks with the same flags. Both requests last longer than the
transport round trip. Their nominal difference is 500 ms. The median of
five paired differences was 499.3 ms on board A and 500.9 ms on board B.
These timed runs are separate from the 50-record waveform check.
