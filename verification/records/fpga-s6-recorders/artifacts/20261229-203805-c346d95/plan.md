# Plan, written before the first run

- Boards: the two boards of pair 2, called A and B. They stay stacked and wired as they are. Each is tested alone.
- FPGA image: S.6 candidate, sha256 `91ff4438f1fcf051717f7c760c01815d9ddb0de72d3716d34f09c020f153a3d0`, loaded into volatile memory.
- Program: `fpga/icepi_zero/examples/s6_buffer_loopback.asm`. The pass rule is the one in `fpga/icepi_zero/README.md`, "Test both recorders through the FPGA bridge".
- 20 runs on each board. All 40 must pass.
- Then one run on each board of a wrong program, which reports A's time in place of B's. The grader must reject both because of the times.
- Every run counts and every raw trace is kept.
- Afterwards both boards get back the image they had before.
