# The on-chip classifier

Names the protocol on four pins from inside the chip, as early as it is sure,
while the edges it saw stay in the shared buffer (DR 0037).

| engine | program | does |
|---|---|---|
| 1 | `edge_capture.asm` | stores every change on the pins with its time |
| 2 | `classifier/front.asm`, `look.asm`, `rare.asm` | keeps a list of up to 64 edges, turns it into a row of measurements at 8, 10, 12, ... edges |
| 3 | `classifier/decide.asm`, `answer.asm` | adds up trained tables, answers once one protocol leads |
| 0 | `classifier/show.asm` | starts them, shows the answer on `UO_OUT` |
| 0 | `classifier/listen.asm` | instead of `show.asm`: starts over after 17 ms without an edge, so it can listen for ever |

* `on_chip.py` is the exact integer model. `test_firmware_classifier.py` checks
  every row, total and answer of the RTL against it.
* `on_chip_train.py` fits `on_chip_tables.json`; `--check` refits and compares.
* `firmware/tools/gen_classifier.py` builds the two images, and refuses tables
  whose totals could leave a signed byte.
* `exam/run.py SEED` plays the test mixture into the RTL's pins and reads the
  answers from its pins.

A row holds relative times only, except the last measurement of the one-wire
tables: the shortest pulse, in cycles. Without it, WS2812 at its fixed 800 kbit/s
looks like a UART or noise at another speed.

The several-wire tables also train on I2C addresses that nobody acknowledges
(`unanswered` in `on_chip_train.py`). The study's I2C signals always have a
target; on the boards Board B only listens, and those addresses stayed unnamed.

`generate.py` pauses 0 to 40 bits after every UART byte. The first version of the
tables was trained and examined on that alone, and it took bytes sent one after
another, the usual way, for CAN or an unknown signal. `steady_uart.py` makes such
messages; this version trains on them as well. To learn both, the 12 one-wire
tables with 32 leaves became 22 with 16, in the same memory.

Seeds `small-fit`, `small-fit-i`, `small-cal`, `small-val`, `val-steady` and those
that start with `dev-` were used to train, set limits and choose between variants;
results on them are not an exam. Nor are those on `chip-exam-1` to `chip-exam-3`:
they belong to earlier versions. `chip-exam-4` and `steady-exam-1` are the exams of
this version, each run once after the tables were committed. The committed test set
(seed 864002) has not been used for this classifier.
