# Constraints for place and route: LibreLane's own base.sdc, plus one clock-tree change.
source $::env(SCRIPTS_DIR)/base.sdc

# TritonCTS builds a separate small clock tree for the five memories and puts a chain of delay
# buffers in front of it, so that their clock arrives with the registers' clock. The longest paths
# all start at a memory output, so that delay (about 0.6 ns at the slow corner) is lost time.
# LibreLane's CTS_DELAY_BUFFER_DERATE_PCT has no effect in OpenROAD 26.4, and -no_insertion_delay
# merges the two trees. So this takes the chain out again, right after the tree is built and
# before any timing repair. All later steps and the final timing check see the real tree.
if { [llength [info commands ::clock_tree_synthesis]] && ![llength [info commands ::cts_with_delay_chain]] } {
    rename ::clock_tree_synthesis ::cts_with_delay_chain
    proc ::clock_tree_synthesis { args } {
        ::cts_with_delay_chain {*}$args
        set block [[[ord::get_db] getChip] getBlock]
        set root [$block findNet $::env(CLOCK_NET)]
        set removed 0
        foreach inst [$block getInsts] {
            if { ![string match "delaybuf_*" [$inst getName]] } { continue }
            set out ""
            foreach pin [$inst getITerms] {
                if { [$pin isOutputSignal] } { set out [$pin getNet] }
            }
            foreach pin [$out getITerms] {
                if { [$pin isInputSignal] && ![string match "delaybuf_*" [[$pin getInst] getName]] } {
                    $pin disconnect
                    $pin connect $root
                }
            }
            odb::dbInst_destroy $inst
            odb::dbNet_destroy $out
            incr removed
        }
        puts "\[INFO\] pnr.sdc: removed $removed delay buffers from the memories' clock"
    }
}
