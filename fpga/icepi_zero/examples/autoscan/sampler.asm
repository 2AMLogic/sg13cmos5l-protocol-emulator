 ; Passive sampler for the isolated replay fixture. UIO is input only.
 ; One byte every three clocks. The bridge run-length encodes UO changes.
loop:   IN    R0, UIO_IN
        OUT   UO_OUT, R0
        JMP   loop
