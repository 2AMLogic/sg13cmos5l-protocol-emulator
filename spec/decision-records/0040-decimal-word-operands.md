# 0040. Decimal operands of the `.word` directive

Status: **Proposed 2026-12-31.** Issue #1104.

The DR 0037 assembler amendment in `spec/isa-freeze.json` adds a literal
data word. Its frozen implementation in `firmware/tools/asm.py` recognizes
a decimal digit string or one to four hex digits after `0x`, and specifies
the range 0 through 65535. The Python conversion selected the base from
the prefix, so `0007` matched the decimal grammar and then raised an
uncaught exception. The browser already reads it as seven.

This is a conformance fix under DR 0017. Parse decimal digits in base ten
regardless of padding, retain the existing hex format, and diagnose an
out-of-range value on the directive's line. Row 13's WS2812 and PS/2 programs contain
no padded decimal words. Their images and timing are unaffected.
