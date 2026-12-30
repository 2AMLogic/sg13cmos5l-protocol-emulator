set c $::env(CORNER)
set m [expr {$c eq "fast_1p32V_m40C" ? "fast_1p32V_m55C" : $c}]
read_liberty lib/sg13cmos5l_stdcell_$c.lib
read_liberty lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_$m.lib
read_liberty lib/tt_2am_owl_emblem.lib
read_verilog design.v
link_design tt_um_2amlogic_protocol_emulator
read_sdc period-20.sdc
read_spef design.spef
puts "== $c worst slack over the design, then from each USB input flop, 20 ns"
report_worst_slack -max -digits 4
foreach f $::env(FLOPS) { puts "-- from $f"; report_checks -path_delay max -digits 4 -format end -from [get_pins $f/CLK]; report_checks -path_delay max -digits 4 -from [get_pins $f/CLK] -format summary }
exit
