; handoff.asm -- Engine 0 page 0 (data_page = 2): start capture + classifier,
; track 24-bit CYC wraps (live_ep in UIO_OD), non-UART forwarder, clean handoff,
; rare glitch-undo, kl_ini + shared call_rew, k_next, finish_solve, emit_byte.
; PIN_UIO_MASK is cleared to 0x00 at start so uio_oe == 0x00 always.

.equ V_META_CNT  214     ; .hi = meta_cnt (0..56 pre-handoff edges in META_BASE)
.equ V_RET       215     ; .hi = pull_ret_page, .lo = pull_ret_pc
.equ V_RAW_IDX   216     ; .hi = raw_idx  [rewind clear start, right after V_RET!]
.equ V_WMASK     217     ; .hi = wmask (0x10..0x80)
.equ V_NCLEAN    218     ; .hi = n_clean
.equ V_CUR       219     ; .hi = cur_ep, .lo = cur_shi [rewind clear end]
.equ V_PREV      220     ; 220..222: 3 words (.hi = prev_slo, prev_shi, prev_ep)
.equ V_SH        223     ; .hi = sh_s (immediately after V_PREV+2 = 222!)
.equ V_PMIN      224     ; .hi = pmin_hi7, .lo = pmin_lo7 (after V_SH = 223!)
.equ V_MK        225     ; .hi = m_pulses (3..35), .lo = k (6..1)
.equ V_FLAGS     226     ; .hi = flags (0x10 == unique non-aliasing k)
.equ V_BEST      227     ; .hi = best_tc, .lo = best_sh (after V_FLAGS = 226!)
.equ META_BASE   228     ; 228..255 (28 words = 56 bytes of (chi&0x80)|(ep&0x7F))
.equ META_CAP    56
.equ MAX_CLEAN   22

start:
        LDI   R3, 0x00          ; R3 = meta_cnt (0..48)
        WCTL  PIN_UIO_MASK, R3
        WCTL  MBOX_STATUS, R3   ; mbox_dest_0 = 0 (self scratch after handoff)
        LDI   R0, 2
        WCTL  PM_PAGE, R0       ; data_page = 2
        LDI   R0, 0x21
        WCTL  BUF_CFG, R0
        LDI   R0, 0x0F
        WCTL  ENG_CTRL, R0

wait_mbox:
        LDI   R0, at(handoff.wm_meta)
        JMP   sync_lap
wm_meta:
        LDI   R2, META_CAP
        SUB   R2, R3
        BZ    wm_mbox
        SHF   R0, RIGHT
        SUB   R0, R3
        BZ    wm_mbox
wm_put:
        RCTL  R0, UIO_OD
        MOV   R2, R3
        SHF   R2, RIGHT
        LDI   R1, META_BASE
        ADD   R2, R1
        WCTL  PM_ADDR, R2
        RCTL  R1, PM_DATA_HI
        LDI   R2, 1
        AND   R2, R3
        BNZ   wm_lo
        MOV   R1, R0
wm_lo:  WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R0
        LDI   R2, 1
        ADD   R3, R2
        JMP   wait_mbox

wm_mbox:
        RCTL  R0, MBOX_STATUS
        LDI   R1, 0x80
        AND   R0, R1
        BZ    wait_mbox
        RCTL  R0, MBOX_DATA
        MOV   R1, R0
        LDI   R2, 0x02
        SUB   R1, R2
        BZ    uart_handoff
non_uart:
        LDI   R1, 0x01
        WCTL  ENG_CTRL, R1
        SHF   R0, LEFT
        LDI   R1, 0x18
        AND   R1, R0
        BNZ   nu_sh
        LDI   R1, 0x60
        OR    R0, R1
        JMP   nu_out
nu_sh:  SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
        SHF   R0, LEFT
nu_out: OUT   UO_OUT, R0
        HALT

uart_handoff:
        LDI   R0, 0x03
        WCTL  ENG_CTRL, R0
        LDI   R2, V_META_CNT
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R3
        WCTL  PM_DATA_LO, R3

handoff_try:
        LDI   R0, at(handoff.ht_quiet)
        JMP   sync_lap
ht_quiet:
.cyclesec handoff_window
        IN    R0, UIO_IN
        RCTL  R2, BUF_WLO
        RCTL  R3, BUF_WHI
        WAIT  6
        IN    R1, UIO_IN
        SUB   R1, R0
        BNZ   handoff_try
        LDI   R0, 0x01
        WCTL  BUF_CFG, R0
        WAIT  8
        RCTL  R0, BUF_WLO
        RCTL  R1, BUF_WHI
.endcyclesec
        SUB   R0, R2
        BNZ   abort_race
        SUB   R1, R3
        BNZ   abort_race
        LDI   R0, 0x01
        AND   R0, R2
        BNZ   abort_race
        LDI   R0, at(uart_solve.scan_start)
        JMP   go_p2_0

sync_lap:
        WCTL  UIO_DIR, R0
        RCTL  R0, BUF_WLO
        RCTL  R1, BUF_WHI
        LDI   R2, 3
        SUB   R2, R1
        BZ    abort_lap
        WCTL  PM_ADDR, R0
        RCTL  R0, CYC_LO
        RCTL  R1, CYC_HI
        SHF   R1, RIGHT
        LDI   R0, 0x40
        AND   R1, R0
        RCTL  R2, LINE_CFG
        WCTL  LINE_CFG, R1
        SUB   R2, R1
        BZ    sl_nw
        RCTL  R0, UIO_OD
        LDI   R1, 1
        ADD   R0, R1
        WCTL  UIO_OD, R0
sl_nw:  RCTL  R0, PM_ADDR
        RCTL  R2, UIO_DIR
        WCTL  RUN, R2

; Entry from pe_peek: R0 = slo1, R1 = slo0, crc_ptr == 1 (shi0).
glitch_rare:
        MOV   R2, R0
        SUB   R2, R1
        LDI   R3, 0xF0
        AND   R3, R2
        BZ    gr_dt
        LDI   R2, at(uart_scan.pe_keep)
        JMP   gr_go1
gr_dt:  RCTL  R3, CRC_STATE     ; shi0
        LDI   R2, 0x80
        AND   R0, R2
        XOR   R0, R2
        AND   R1, R0
        BZ    gr_nc
        LDI   R0, 1
        ADD   R3, R0
gr_nc:  RCTL  R0, BUF_LO        ; shi1
        SUB   R3, R0
        BNZ   gr_rew
        WAIT  2
        RCTL  R2, BUF_HI        ; pins1
        RCTL  R1, CRC_STATE     ; pins0
        RCTL  R3, CRC_STATE     ; chg0
        XOR   R1, R3
        XOR   R1, R2
        LDI   R3, 0xF0
        AND   R1, R3
        BNZ   gr_rew
        MOV   R1, R0
        RCTL  R0, BUF_LO
        LDI   R0, at(uart_scan.pull_edge)
        LDI   R2, at(uart_scan.unwrap_rec)
        JMP   gr_go1
gr_rew: LDI   R2, at(uart_scan.pe_rew)
gr_go1: LDI   R3, page(uart_scan, 2)
        WCTL  PM_PAGE, R3
        WCTL  RUN, R2

; Entry from uart_solve.kl_tx: R0 = T (34..76), R1 = k (1..6)
kl_ini: WCTL  UIO_DIR, R0
        LDI   R2, 0x3F
        WCTL  CRC_CFG, R2
        LDI   R3, 0x88
        WCTL  CRC_POLY, R3      ; poly[0] = biased sum_hd (0x88)
        WCTL  MBOX_DATA, R3
        SHF   R0, RIGHT         ; R0 = T >> 1
        MOV   R2, R0
        SHF   R2, RIGHT         ; R2 = T >> 2 (base tol)
        WCTL  CRC_POLY, R2      ; poly[1] = T >> 2
        LDI   R3, 1
        SUB   R1, R3
        BZ    kl_w2
        MOV   R0, R2            ; k != 1 -> poly[2] = T >> 2
kl_w2:  WCTL  CRC_POLY, R0      ; poly[2] = (T >> 1) if k==1 else (T >> 2)
        LDI   R0, page(uart_stream, 2)
        LDI   R1, at(uart_stream.pb_ret)

call_rew:
        LDI   R2, V_RET
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1    ; PM_ADDR -> V_RAW_IDX
        LDI   R0, 0
        WCTL  UIO_OD, R0
        WCTL  BUF_RLO, R0
        WCTL  BUF_RHI, R0
rp_clr: WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R0
        RCTL  R1, PM_ADDR
        LDI   R2, V_PREV
        SUB   R1, R2
        BNZ   rp_clr
        LDI   R2, at(uart_scan.pull_edge)
        JMP   gr_go1

k_next:
        LDI   R2, V_MK
        WCTL  PM_ADDR, R2
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R3, 1
        SUB   R1, R3
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R0
        WCTL  PM_DATA_LO, R1
        BZ    finish_solve
        LDI   R0, at(uart_solve.k_loop)
go_p2_0:
        LDI   R2, page(uart_solve, 2)
        WCTL  PM_PAGE, R2
        WCTL  RUN, R0

finish_solve:
        RCTL  R0, PM_DATA_HI
        OR    R0, R0
        BNZ   fs_nz
        RCTL  R2, PIN_UO_MASK
        OR    R2, R2
        BZ    abort_frame
fs_nz:  LDI   R3, 0x10
        SUB   R0, R3
        BNZ   abort_unsure
        RCTL  R0, PM_DATA_LO    ; PM_ADDR -> V_BEST
        RCTL  R0, PM_DATA_HI
        RCTL  R1, PM_DATA_LO
        LDI   R2, V_SH
        WCTL  PM_ADDR, R2
        WCTL  PM_DATA_HI, R1
        WCTL  PM_DATA_LO, R1
        LDI   R2, 0xFF
        WCTL  PIN_UO_MASK, R2
        LDI   R3, 0x40
        OUT   UO_OUT, R3
        LDI   R0, page(uart_stream, 2)
        LDI   R1, at(uart_stream.st_wsr)
        JMP   call_rew

abort_lap:
        LDI   R0, 0x01
        JMP   emit_lost
abort_race:
        LDI   R0, 0x02
        JMP   emit_lost
abort_frame:
        LDI   R0, 0x03
        JMP   emit_lost
abort_unsure:
        LDI   R0, 0x04
emit_lost:
        LDI   R1, 0x01
        WCTL  ENG_CTRL, R1
        LDI   R1, 0xFF
        WCTL  PIN_UO_MASK, R1
        LDI   R3, 0x21

emit_byte:
st_nib: MOV   R1, R0
        LDI   R2, 0x0F
        AND   R1, R2
        LDI   R2, 0xE0
        AND   R2, R3
        OR    R1, R2
        OUT   UO_OUT, R1
        LDI   R2, 0x10
        OR    R1, R2
        OUT   UO_OUT, R1
        XOR   R1, R2
        OUT   UO_OUT, R1
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        LDI   R2, 1
        XOR   R3, R2
        AND   R2, R3
        BZ    st_nib
        LDI   R1, 0x21
        SUB   R3, R1
        BNZ   em_ret
        HALT
em_ret: LDI   R0, at(uart_stream.st_em2)
        LDI   R1, page(uart_stream, 2)
        WCTL  PM_PAGE, R1
        WCTL  RUN, R0
