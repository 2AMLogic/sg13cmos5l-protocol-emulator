set c $::env(CORNER)
set m [expr {$c eq "fast_1p32V_m40C" ? "fast_1p32V_m55C" : $c}]
read_liberty lib/sg13cmos5l_stdcell_$c.lib
read_liberty lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_$m.lib
read_liberty lib/tt_2am_owl_emblem.lib
read_verilog design.v
link_design tt_um_2amlogic_protocol_emulator
read_sdc $::env(SDC)
read_spef design.spef
puts "== $c $::env(SDC)"
report_worst_slack -max -digits 4
report_worst_slack -min -digits 4
report_tns -max -digits 4
report_tns -min -digits 4
report_check_types -violators -max_delay -min_delay -recovery -removal -min_pulse_width -min_period
report_checks -path_delay max -digits 4 -format summary
report_checks -path_delay max -digits 4 -format end -group_count 3
exit
