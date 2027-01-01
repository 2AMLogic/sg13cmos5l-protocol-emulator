# Use LibreLane's base constraints unchanged at every stage.
source $::env(SCRIPTS_DIR)/base.sdc

# TritonCTS inserts a delay chain on the SRAM branch to match the longer
# register clock tree. Give the six SRAMs the early clock instead, moving
# the existing delay chain to the register branch before timing repair.
# All later checks use the resulting physical tree and propagated clocks.
if {[llength [info commands ::clock_tree_synthesis]] && ![llength [info commands ::cts_with_delay_chain]]} {
    rename ::clock_tree_synthesis ::cts_with_delay_chain
    proc ::clock_tree_synthesis {args} {
        ::cts_with_delay_chain {*}$args
        set block [[[ord::get_db] getChip] getBlock]
        set clock $::env(CLOCK_NET)
        set root [$block findNet $clock]
        set reg [$block findInst clkbuf_regs_0_${clock}]
        set mem [$block findInst clkbuf_0_${clock}]
        if {$reg eq "NULL" || $mem eq "NULL"} {error "Need two separate clock trees"}
        set rpin [$reg findITerm A]
        set mpin [$mem findITerm A]
        set delayed [$mpin getNet]
        if {[[$rpin getNet] getName] ne $clock} {error "Unexpected register clock driver"}
        set net $delayed
        set n 0
        while {[$net getName] ne $clock} {
            set driver ""
            foreach pin [$net getITerms] {
                if {[$pin isOutputSignal]} {set driver [$pin getInst]}
            }
            if {$driver eq "" || ![string match "delaybuf_*" [$driver getName]] ||
                [llength [$net getITerms]] != 2 || [incr n] > 16} {
                error "Unexpected CTS delay chain on [$net getName]"
            }
            set net [[$driver findITerm A] getNet]
        }
        if {!$n} {error "Expected CTS delay buffers before the SRAM tree"}
        $mpin disconnect
        $rpin disconnect
        $mpin connect $root
        $rpin connect $delayed
        puts "\[INFO\] pnr.sdc: moved $n clock buffers from the SRAM tree to the register tree"
    }
}
