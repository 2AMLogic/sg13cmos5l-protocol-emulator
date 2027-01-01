; One 24-bit WS2812 pixel on virtual UIO6, GRB 0x353535.
; Each cell lasts 75 clocks at 60 MHz, with 24 or 48 high clocks.
; Rotate 0x35 left every bit, using the flag that SHF preserves.
        LDI R0, 0x35
        LDI R1, 24
        LDI R2, 0x40
        WCTL UIO_DIR, R2
bit:
        OUT UIO_OUT, R2
        LDI R3, 0x80
        AND R3, R0
        BZ zero
        WAIT 42
        LDI R3, 0
        OUT UIO_OUT, R3
        WAIT 16
        JMP shift
zero:
        WAIT 18
        LDI R3, 0
        OUT UIO_OUT, R3
        WAIT 41
shift:
        SHF R0, LEFT
        BZ clear
        LDI R3, 1
        OR R0, R3
        JMP next
clear:
        WAIT 2
next:
        LDI R3, 1
        SUB R1, R3
        BNZ bit
        HALT
