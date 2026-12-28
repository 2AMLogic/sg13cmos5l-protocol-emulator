; Pull uio[3] low for 100 cycles on an open-drain line, then release it
        LDI   R0, 0x08
        LDI   R1, 0x00
        OUT   UIO_OUT, R0       ; released level first...
        WCTL  UIO_OD, R0        ; ...then switch the pin to open drain
        OUT   UIO_OUT, R1       ; pull low
        WAIT  98                ; 99 cycles; the next OUT makes 100
        OUT   UIO_OUT, R0       ; release: the pull-up takes the line high
        WAIT  49                ; give the pull-up time
        IN    R2, UIO_IN        ; read the line itself
        HALT
