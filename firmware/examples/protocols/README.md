# Protocol and instrument programs

[Browse the complete table](TABLE.md) for the program keys, rates, pin assignments, tests and references. The examples run on a 50 MHz engine in the [1,024-word design](../../../docs/submission/architecture.md). Each example assembles into its own loadable image. They use the existing instruction set.

A row describes one tested operation. A SpaceWire startup sequence sends NULL characters. A GPIB talker sends a query and waits for a listener. The SD reader assumes a selected card and checks the response and block CRCs without retaining the block. Some other examples emit a single symbol, a preamble or a fixed frame. The readers use the input pins at run time. The table identifies which behavior to expect.

All measurements are digital. A detector, receiver or suitable physical interface must supply conditioned inputs. An output may represent the control signal for an external device or transceiver. In particular, the FSK tests generate logic transitions and the X10 test generates a carrier gate against a synthetic timing reference. No analog interface, equipment compatibility or fabricated silicon is evaluated here.

## Build one or all

Run these commands from the repository root with Python 3.10 or later. The assembler, instruction model and loader use the standard library.

```sh
lab=firmware/examples/protocols
work=$(mktemp -d)
python3 "$lab/lab.py" list
python3 "$lab/lab.py" build sd_1bit --out "$work"
python3 firmware/tools/pages.py "$work/rebuilt.hex" "$work"/sd_1bit/p*.asm
cmp "$work/rebuilt.hex" "$work/sd_1bit/sd_1bit.hex"
python3 firmware/tools/loadseq.py "$work/rebuilt.hex" -o "$work/serial-steps.json"
python3 "$lab/lab.py" build --out "$work"
python3 firmware/tools/loadseq.py --check "$work"/*/*.hex
```

Each directory contains the linked image and its assembly pages in load order. A line in the image is one four-digit hexadecimal instruction followed by a newline. Use the direct serial pin loader for the complete collection. The UART boot frame accepts one page. Images longer than 256 words need the candidate’s paged program memory. A short image can also use new features such as the cycle counter.

## Check the measurements

```sh
python3 "$lab/lab.py" check measurements
python3 "$lab/lab.py" audit
python3 "$lab/lab.py" sweep
python3 "$lab/rtl.py" instruments --out "$work/instruments.json"
cmp "$work/instruments.json" "$lab/records/instruments.json"
klt functional-verification verification/request-protocol-examples.json --outdir "$work/icarus" --format json
```

- `check` assembles the programs, round-trips the load sequence, applies the stimuli to the instruction model, then runs the pin decoders and fault tests. Pass a program key or a group, or omit it for the full suite.
- `audit` also checks the stored image hashes, durations, stimuli, ordered changes and fault counts, replays the recorded signals through the decoders and compares every change to the instruction model. A full audit also checks the [generated table](TABLE.md).
- `sweep` checks individual bit flips separately from the stored fault counts. It tests all 24 output and enable bits at every change in short captures and at 32 evenly spaced changes in longer ones.
- `rtl.py` uses Verilator and a C++ compiler to build the Tiny Tapeout top and behavioral memories from [the source list](../../../verification/request-protocol-examples.json). It shifts each word in through the serial pins, then checks every external transition, including direction changes, against the model and runs the decoder on the captured outputs. Omitting the group runs all cases. This is a functional simulation without layout delays. The committed captures were produced with Verilator 5.054.
- The Icarus/cocotb bench in [verification](../../../verification/test_protocol_examples.py) runs cases up to 12,000 clocks on a second simulator. Longer captures include whole seconds of simulated time.

## Read a capture

Files under `records/` contain a JSON object keyed by test case. Suffixes such as `.stall`, `.absent` and `.corrupt` identify alternate stimuli for the same firmware. A cycle is 20 ns. Edge 0 is the switch from loading to execution. Serial loading clocks are excluded from `cycles`.

| Field | Meaning |
|---|---|
| `image`, `words` | SHA-256 of the exported hex file and its 16-bit word count |
| `inputs` | Rising edge mapped to `[ui_in, uio_in]`. Values persist until changed and edge 0 sets initial stimulus. |
| `events` | Initial state, then `[edge, uo_out, uio_out, uio_oe]` only when a pin changes. A zero output enable releases the corresponding bidirectional line. |
| `rejected` | Counts of rejected stuck bits, faults starting after reset, time changes, missing events and inverted events |

Every decoder must reject each changing output or enable bit forced low and high, high faults starting at edge 1, both −15% and +15% event-time changes, and removal or inversion of the first, middle and last changes. These are targeted tests. A decoder can still miss other faults. Separate generator and decoder modules were developed together. The examples do not expand the original [contest coverage claims](../../../README.md#protocols).

## Add a program

Add an `Example` to a group and a matching `Case` to its `check_*.py` module. The decoder receives captured pin states only. Make reference assertions about the operation in the table and use input changes to exercise timing and failure paths. To refresh one group after reviewing the changes, capture a new file, inspect it against the old one, then replace the corresponding file under `records/`. Regenerate the table with `python3 "$lab/lab.py" table > "$lab/TABLE.md"` and run the full audit.
